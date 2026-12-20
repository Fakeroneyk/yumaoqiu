using Microsoft.Win32.SafeHandles;
using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

// Compile only with QualityPending.cs. In this test assembly the unqualified
// FileStream wraps the real NTFS handle so we can interrupt a write or flush.
// No injectable I/O or command line is added to the shipping host.
internal sealed class FileStream : System.IO.FileStream
{
    internal static Action BeforeWrite, AfterFlush, AfterClose;
    internal static Action<byte[]> AfterRead;

    public FileStream(SafeFileHandle handle, FileAccess access) : base(handle, access) {}

    public override void Write(byte[] buffer, int offset, int count)
    {
        if (BeforeWrite != null) BeforeWrite();
        base.Write(buffer, offset, count);
    }

    public override void Flush(bool disk)
    {
        base.Flush(disk);
        if (disk && AfterFlush != null) AfterFlush();
    }

    public override int Read(byte[] buffer, int offset, int count)
    {
        int read = base.Read(buffer, offset, count);
        if (read > 0 && AfterRead != null) AfterRead(buffer);
        return read;
    }

    protected override void Dispose(bool disposing)
    {
        base.Dispose(disposing);
        if (disposing && AfterClose != null) AfterClose();
    }
}

// The test binary can pause after an actual missing-file result without
// changing that result or altering the application assembly.
internal static class Marshal
{
    [ThreadStatic] internal static Action FirstMissing;

    internal static int GetLastWin32Error()
    {
        int error = System.Runtime.InteropServices.Marshal.GetLastWin32Error();
        if (error == 2 && FirstMissing != null)
        {
            var pause = FirstMissing;
            FirstMissing = null;
            pause();
        }
        return error;
    }
}

internal static class QualityPendingTests
{
    static readonly string Archive = new string('a', 32), Other = new string('b', 32);
    static readonly byte[] A = Wire(Archive, '1'), B = Wire(Archive, '2'), Foreign = Wire(Other, '3');
    static int checks;

    static byte[] Wire(string archive, char operation)
    {
        return Encoding.ASCII.GetBytes("{\"v\":1,\"op\":\"quality.save\",\"id\":\"" + new string(operation, 32) +
            "\",\"archive\":\"" + archive + "\",\"rev\":1,\"body\":{\"fingerprint\":\"" + new string('c', 64) +
            "\",\"clip\":{\"stream\":0,\"startTicks\":\"0\",\"stopTicks\":\"10\",\"firstPts\":\"-2\",\"frames\":2}," +
            "\"version\":0,\"answers\":{\"court\":\"good\",\"feet\":\"keep\",\"far\":\"adjust\",\"shake\":\"keep\"}," +
            "\"observed\":false,\"sample\":\"" + new string('d', 32) + "\",\"restore\":0}}\n");
    }

    static void Check(bool ok)
    {
        if (!ok) throw new Exception("failed check " + (checks + 1));
        ++checks;
    }

    static void Reject(Action call)
    {
        try { call(); }
        catch (IOException) { ++checks; return; }
        catch (InvalidDataException) { ++checks; return; }
        throw new Exception("unexpected success " + (checks + 1));
    }

    sealed class Case
    {
        internal readonly string Work, Folder, Pending, Stage, Active;
        internal readonly QualityPending Writer;

        internal Case()
        {
            Work = Directory.CreateDirectory(Guid.NewGuid().ToString("N")).FullName;
            Folder = Path.Combine(Work, "quality-pending");
            Pending = Path.Combine(Folder, Archive + ".pending");
            Stage = Path.Combine(Folder, Archive + ".stage");
            Active = Path.Combine(Work, "quality-pending-" + Archive + ".active");
            Writer = Open(false);
        }

        internal QualityPending Open(bool readOnly)
        {
            return new QualityPending(Work, Archive, readOnly);
        }

        internal void Blocked()
        {
            Reject(() => Open(true).Read());
            Reject(() => Open(false).Read());
            Reject(() => Open(false).Publish(B, 1));
            Reject(() => Writer.Resolve(A, 1));
        }
    }

    static void Invalid()
    {
        var c = new Case();
        foreach (string path in new[] { null, "", ".", "Z:relative", @"\\invalid.invalid\work",
            @"\\?\" + c.Work, c.Work + @"\.", c.Work + @"\", c.Work + ":other", c.Work + " " })
            Reject(() => new QualityPending(path, Archive, false));
        foreach (string key in new[] { null, "", Other.ToUpperInvariant(), Archive + "\n", "../item", Archive + "0" })
            Reject(() => new QualityPending(c.Work, key, false));
        string wire = Encoding.ASCII.GetString(A);
        foreach (byte[] data in new[] { null, new byte[0], new byte[2049], Foreign, A.Take(A.Length - 1).ToArray(),
            A.Concat(new byte[] { 10 }).ToArray(), Encoding.ASCII.GetBytes(wire.Replace("save", "lookup")),
            Encoding.ASCII.GetBytes(wire.Replace("good", @"C:\private")),
            Encoding.UTF8.GetBytes(wire.Replace("good", "证据")),
            Encoding.ASCII.GetBytes(wire.Replace("good", new string('x', 2049))) })
        {
            Reject(() => c.Writer.Publish(data, 1));
            Reject(() => c.Writer.Resolve(data, 1));
        }
        Check(c.Writer.Read() == null && c.Open(true).Read() == null);
        foreach (int count in new[] { 0, -1, Int32.MinValue })
        {
            Reject(() => c.Writer.Publish(A, count));
            Reject(() => c.Writer.Resolve(A, count));
        }
        Check(c.Writer.Recordings == 0);
        Reject(() => c.Open(true).Publish(A, 1));
        Reject(() => c.Open(true).Resolve(A, 1));
        Reject(() => c.Writer.Resolve(A, 1));
        Check(Directory.GetFileSystemEntries(c.Work).Length == 0);
    }

    static void RoundTrip()
    {
        var c = new Case();
        var reader = c.Open(true);
        var other = new QualityPending(c.Work, Other, false);
        byte[] data = (byte[])A.Clone();
        c.Writer.Publish(data, 1);
        data[0] ^= 1;
        byte[] record = File.ReadAllBytes(c.Pending);
        Check(record.Length == 40 + A.Length + 32 && record.Skip(40).Take(A.Length).SequenceEqual(A));
        Check(Encoding.ASCII.GetString(record, 0, 36) == "RLQ2" + Archive);
        Check(record.Skip(36).Take(4).SequenceEqual(new byte[] { 1, 0, 0, 0 }));
        Check(!File.Exists(c.Stage) && new FileInfo(c.Active).Length == 32);
        Check(reader.Read().SequenceEqual(A) && reader.Recordings == 1);
        reader.Read()[0] ^= 1;
        Reject(() => reader.Resolve(A, 1));
        Reject(() => c.Writer.Publish(A, 1));
        Reject(() => c.Open(false).Publish(B, 1));
        Reject(() => c.Writer.Resolve(B, 1));
        Check(other.Read() == null);
        other.Publish(Foreign, 1);
        Check(other.Read().SequenceEqual(Foreign));
        var restart = c.Open(false);
        Check(restart.Read().SequenceEqual(A) && restart.Recordings == 1);
        Check(File.ReadAllBytes(c.Pending).SequenceEqual(record));
        restart.Resolve(A, 1);
        Check(restart.Recordings == 0);
        Check(reader.Read() == null && !File.Exists(c.Active) && !File.Exists(c.Pending));
        Check(reader.Recordings == 0);
        Check(other.Read().SequenceEqual(Foreign));
        restart.Publish(B, 1);
        Reject(() => c.Writer.Resolve(A, 1));
        Check(reader.Read().SequenceEqual(B));
        restart.Resolve(B, 1);
        other.Resolve(Foreign, 1);
        Check(reader.Read() == null && Directory.GetFiles(c.Folder).Length == 0);
    }

    static void Counts()
    {
        var c = new Case();
        var reader = c.Open(true);
        byte[] payload = Encoding.ASCII.GetBytes(Encoding.ASCII.GetString(A)
            .Replace("\"rev\":1,", "\"rev\":2147483648,"));
        foreach (int count in new[] { 2, 0x01020304, Int32.MaxValue })
        {
            c.Writer.Publish(payload, count);
            Check(c.Writer.Recordings == count && reader.Read().SequenceEqual(payload) && reader.Recordings == count);
            byte[] data = File.ReadAllBytes(c.Pending);
            byte[] proof = File.ReadAllBytes(c.Active);
            if (count == 0x01020304)
                Check(data.Skip(36).Take(4).SequenceEqual(new byte[] { 4, 3, 2, 1 }));
            var fresh = c.Open(false);
            Check(fresh.Recordings == 0 && fresh.Read().SequenceEqual(payload) && fresh.Recordings == count);
            Reject(() => fresh.Resolve(payload, count - 1));
            Reject(() => c.Open(false).Resolve(payload, 1));
            Check(File.ReadAllBytes(c.Pending).SequenceEqual(data) && File.ReadAllBytes(c.Active).SequenceEqual(proof));
            fresh.Resolve(payload, count);
            Check(fresh.Recordings == 0 && reader.Read() == null && reader.Recordings == 0);
        }
    }

    static void Corruption()
    {
        var c = new Case();
        c.Writer.Publish(A, 1);
        byte[] record = File.ReadAllBytes(c.Pending);
        foreach (int i in new[] { 0, 4, 36, 37, 38, 39, 41, record.Length - 1 })
        {
            byte[] bad = (byte[])record.Clone();
            bad[i] ^= 1;
            File.WriteAllBytes(c.Pending, bad);
            c.Blocked();
            Check(File.ReadAllBytes(c.Pending).SequenceEqual(bad));
        }
        foreach (int n in new[] { 0, 36, 39, 40, record.Length - 1, record.Length + 1, 4096 })
        {
            byte[] bad = (byte[])record.Clone();
            Array.Resize(ref bad, n);
            File.WriteAllBytes(c.Pending, bad);
            c.Blocked();
            Check(File.ReadAllBytes(c.Pending).SequenceEqual(bad));
        }
        // A legacy record has no original count. Never infer it from a later
        // archive snapshot, even when the complete request is still readable.
        byte[] old = record.Take(36).Concat(record.Skip(40)).ToArray();
        old[3] = (byte)'1';
        File.WriteAllBytes(c.Pending, old);
        c.Blocked();
        Check(File.ReadAllBytes(c.Pending).SequenceEqual(old));
        File.WriteAllBytes(c.Pending, record);
        byte[] guard = File.ReadAllBytes(c.Active);
        File.WriteAllBytes(c.Active, new byte[32]);
        c.Blocked();
        File.WriteAllBytes(c.Active, guard);
        File.Move(c.Active, c.Active + ".held");
        c.Blocked();
        File.Move(c.Active + ".held", c.Active);
        Check(c.Writer.Read().SequenceEqual(A));
        File.Move(c.Pending, c.Pending + ".held");
        c.Blocked();
        File.Copy(c.Pending + ".held", c.Pending);
        c.Blocked();
        Check(File.ReadAllBytes(c.Pending).SequenceEqual(record));
    }

    static void Replacement()
    {
        var c = new Case();
        c.Writer.Publish(A, 1);
        var stale = c.Open(false);
        Check(stale.Read().SequenceEqual(A));
        c.Writer.Resolve(A, 1);
        c.Writer.Publish(A, 1);
        Reject(() => stale.Resolve(A, 1));
        Check(c.Open(true).Read().SequenceEqual(A));
        File.Move(c.Active, c.Active + ".old");
        File.Copy(c.Active + ".old", c.Active);
        c.Blocked();

        c = new Case();
        Directory.CreateDirectory(c.Folder);
        var writer = c.Open(false);
        Check(writer.Read() == null);
        Directory.Move(c.Folder, c.Folder + ".old");
        Directory.CreateDirectory(c.Folder);
        Reject(() => writer.Publish(A, 1));
        Check(Directory.GetFileSystemEntries(c.Folder).Length == 0);
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CreateHardLinkW(string name, string source, IntPtr reserved);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern SafeFileHandle CreateFileW(string name, uint access, FileShare share,
        IntPtr security, FileMode mode, uint flags, IntPtr template);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool DeviceIoControl(SafeFileHandle handle, uint control, byte[] input,
        int length, IntPtr output, int size, out int bytes, IntPtr overlapped);

    static void Junction(string name, string target)
    {
        Directory.CreateDirectory(name);
        using (var dir = CreateFileW(name, 0x40000000, FileShare.None, IntPtr.Zero,
            FileMode.Open, 0x02200000, IntPtr.Zero))
        {
            byte[] link = Encoding.Unicode.GetBytes(@"\??\" + target);
            byte[] data = new byte[16 + link.Length + 4];
            BitConverter.GetBytes(0xA0000003U).CopyTo(data, 0); // IO_REPARSE_TAG_MOUNT_POINT
            BitConverter.GetBytes((ushort)(data.Length - 8)).CopyTo(data, 4);
            BitConverter.GetBytes((ushort)link.Length).CopyTo(data, 10);
            BitConverter.GetBytes((ushort)(link.Length + 2)).CopyTo(data, 12);
            link.CopyTo(data, 16);
            int done;
            Check(!dir.IsInvalid && DeviceIoControl(dir, 0x900A4, data, data.Length,
                 IntPtr.Zero, 0, out done, IntPtr.Zero));
        }
    }

    static void Paths(bool links)
    {
        var c = new Case();
        File.WriteAllText(c.Folder, "private");
        c.Blocked();
        Check(File.ReadAllText(c.Folder) == "private");
        if (links)
        {
            c = new Case();
            string outside = Directory.CreateDirectory(c.Work + "-outside").FullName;
            Junction(c.Folder, outside);
            c.Blocked();
            Check(Directory.GetFileSystemEntries(outside).Length == 0);
        }
        c = new Case();
        Directory.Move(c.Work, c.Work + "-old");
        Directory.CreateDirectory(c.Work);
        Reject(() => c.Writer.Publish(A, 1));
        Reject(() => c.Writer.Read());
        Check(Directory.GetFileSystemEntries(c.Work).Length == 0);
        c = new Case();
        c.Writer.Publish(A, 1);
        Directory.Move(c.Folder, c.Folder + "-old");
        c.Blocked();
        Directory.CreateDirectory(c.Folder);
        c.Blocked();
        File.Move(Path.Combine(c.Folder + "-old", Path.GetFileName(c.Pending)), c.Pending);
        c.Blocked();
        foreach (bool marker in new[] { true, false })
        {
            c = new Case();
            c.Writer.Publish(A, 1);
            string name = marker ? c.Active : c.Pending;
            using (File.Open(name, FileMode.Open, FileAccess.Read, FileShare.None))
                c.Blocked();
            Check(c.Writer.Read().SequenceEqual(A));
            if (links)
            {
                Check(CreateHardLinkW(name + ".link", name, IntPtr.Zero));
                c.Blocked();
                Check(File.Exists(name) && File.Exists(name + ".link"));
            }
        }
        c = new Case();
        Directory.CreateDirectory(c.Folder);
        using (var dir = CreateFileW(c.Folder, 0x20, FileShare.None, IntPtr.Zero,
            FileMode.Open, 0x02000000, IntPtr.Zero))
        {
            Check(!dir.IsInvalid);
            c.Blocked();
        }
        Check(!File.Exists(c.Active) && !File.Exists(c.Stage) && !File.Exists(c.Pending));
    }

    static void Interruptions()
    {
        var c = new Case();
        FileStream.BeforeWrite = () => { throw new IOException("disk full", unchecked((int)0x80070070)); };
        try { Reject(() => c.Writer.Publish(A, 1)); }
        finally { FileStream.BeforeWrite = null; }
        Check(!File.Exists(c.Stage) && !File.Exists(c.Pending) && !File.Exists(c.Active));
        c.Writer.Publish(A, 1);
        c.Writer.Resolve(A, 1);
        int writes = 0;
        FileStream.BeforeWrite = delegate
        {
            if (++writes == 2) throw new IOException("disk full", unchecked((int)0x80070070));
        };
        try { Reject(() => c.Writer.Publish(A, 1)); }
        finally { FileStream.BeforeWrite = null; }
        Check(File.Exists(c.Stage) && !File.Exists(c.Active) && !File.Exists(c.Pending));
        Check(c.Open(true).Read().SequenceEqual(A));
        c.Writer.Resolve(A, 1);
        File.WriteAllBytes(c.Stage, new byte[0]);
        c.Blocked();
        Check(File.Exists(c.Stage));
        c = new Case();
        int flushes = 0;
        FileStream.AfterFlush = delegate
        {
            if (++flushes != 1) return;
            Reject(() => Directory.Move(c.Folder, c.Folder + ".held"));
            Reject(() => File.Move(c.Stage, c.Stage + ".held"));
            File.WriteAllText(c.Pending, "raced");
        };
        try { Reject(() => c.Writer.Publish(A, 1)); }
        finally { FileStream.AfterFlush = null; }
        Check(flushes > 0 && File.ReadAllText(c.Pending) == "raced");
        c.Blocked();

        // The original stage name becomes available after the rename. A
        // second record there would make a restart ambiguous before send.
        c = new Case();
        flushes = 0;
        FileStream.AfterFlush = delegate
        {
            if (++flushes != 3) return;
            using (var other = File.Open(c.Stage, FileMode.CreateNew, FileAccess.Write))
                other.WriteByte(42);
        };
        try { Reject(() => c.Writer.Publish(A, 1)); }
        finally { FileStream.AfterFlush = null; }
        Check(flushes == 3 && File.Exists(c.Pending) && File.Exists(c.Active));
        c.Blocked();
        Check(File.ReadAllBytes(c.Stage).SequenceEqual(new byte[] { 42 }));

        // An injected read-back mismatch is a hard failure to publish. The
        // underlying unmodified bytes remain available on the next open.
        for (int point = 1; point <= 3; ++point)
        {
            c = new Case();
            int reads = 0;
            FileStream.AfterRead = data => { if (++reads == point) data[0] ^= 1; };
            try { Reject(() => c.Writer.Publish(A, 1)); }
            finally { FileStream.AfterRead = null; }
            Check(c.Open(true).Read().SequenceEqual(A));
            Reject(() => c.Writer.Publish(B, 1));
        }

        // Abrupt process exit with the actual handles open. Only the original
        // bytes can be recovered, including between flush and publication.
        for (int point = 1; point <= 5; ++point)
        {
            c = new Case();
            var start = new ProcessStartInfo(typeof(QualityPendingTests).Assembly.Location, "--interrupt " + point)
            {
                WorkingDirectory = c.Work, UseShellExecute = false, CreateNoWindow = true
            };
            using (var child = Process.Start(start))
                Check(child.WaitForExit(10000) && child.ExitCode == 70 + point);
            var writer = c.Open(false);
            Check(File.Exists(c.Stage) == (point < 3 || point == 4) && File.Exists(c.Pending) == (point == 3));
            if (point != 5)
            {
                Check(c.Open(true).Read().SequenceEqual(A));
                Reject(() => c.Open(false).Publish(B, 1));
                Check(writer.Read().SequenceEqual(A) && writer.Recordings == 1);
                Reject(() => writer.Resolve(A, 2));
                writer.Resolve(A, 1);
            }
            Check(c.Open(true).Read() == null);
            writer.Publish(B, 1);
            writer.Resolve(B, 1);
        }
    }

    static Case CutReplacement(int point)
    {
        var c = new Case();
        var start = new ProcessStartInfo(typeof(QualityPendingTests).Assembly.Location, "--replace " + point)
        {
            WorkingDirectory = c.Work, UseShellExecute = false, CreateNoWindow = true
        };
        using (var child = Process.Start(start))
            Check(child.WaitForExit(10000) && child.ExitCode == 80 + point);
        Check(File.Exists(c.Pending) == (point <= 2 || point == 7));
        Check(File.Exists(c.Stage) == (point == 3 || point == 4 || point == 6));
        Check(File.Exists(c.Active) == (point != 3));
        if (point == 4 || point == 5) Check(new FileInfo(c.Active).Length > 32);
        return c;
    }

    static void ReplaceInterrupted()
    {
        // Storage layer only. Session tests separately bind real restore commands.
        for (int point = 1; point <= 7; point++)
        {
            var c = CutReplacement(point);
            byte[] expected = point <= 3 ? A : B;
            var reader = c.Open(true);
            Check(reader.Read().SequenceEqual(expected));
            Reject(() => reader.Resolve(expected, 1));
            Reject(() => c.Open(false).Publish(A, 1));
            var prior = c.Open(false);
            Check(prior.Read().SequenceEqual(expected));
            var update = c.Open(false);
            Reject(() => update.Replace(prior, expected, 2, B, 2));
            update = c.Open(false);
            byte[] next = point <= 3 ? B : A;
            update.Replace(prior, expected, 1, next, 1);
            Check(c.Open(true).Read().SequenceEqual(next));
            Check(File.ReadAllBytes(c.Pending)[3] == (byte)'3');
            Check(new FileInfo(c.Active).Length == 32 && !File.Exists(c.Stage));
            update.Resolve(next, 1);
            Check(c.Open(false).Read() == null);
        }
        foreach (int point in new[] { 4, 5 })
        {
            var c = CutReplacement(point);
            var writer = c.Open(false);
            Check(writer.Read().SequenceEqual(B));
            writer.Resolve(B, 1);
            Check(c.Open(true).Read() == null);
        }
        var torn = CutReplacement(4);
        byte[] old = File.ReadAllBytes(torn.Stage);
        File.WriteAllBytes(torn.Stage, old.Take(old.Length - 1).ToArray());
        torn.Blocked();
        File.WriteAllBytes(torn.Stage, old);
        Check(torn.Open(true).Read().SequenceEqual(B));
        var swapped = CutReplacement(5);
        File.Move(swapped.Active, swapped.Active + ".held");
        File.Copy(swapped.Active + ".held", swapped.Active);
        swapped.Blocked();
        var staged = CutReplacement(5);
        File.Move(staged.Active, staged.Stage);
        Check(staged.Open(true).Read().SequenceEqual(B));
        staged.Open(false).Resolve(B, 1);
        Check(staged.Open(true).Read() == null);

        for (int point = 1; point <= 2; point++)
        {
            var c = new Case();
            c.Writer.Publish(A, 1);
            var record = File.ReadAllBytes(c.Pending);
            var proof = File.ReadAllBytes(c.Active);
            int writes = 0;
            FileStream.BeforeWrite = delegate
            {
                if (++writes == point) throw new IOException("disk full", unchecked((int)0x80070070));
            };
            try { Reject(() => c.Open(false).Replace(c.Writer, A, 1, B, 1)); }
            finally { FileStream.BeforeWrite = null; }
            Check(writes == point && File.ReadAllBytes(c.Pending).SequenceEqual(record) &&
                  File.ReadAllBytes(c.Active).SequenceEqual(proof));
            Check(c.Open(true).Read().SequenceEqual(A));
        }
    }

    // Freeze the writer between durable names while the reader observes
    // absence at two different moments. It must not infer an empty workspace.
    static void MovingRecord()
    {
        var c = new Case();
        c.Writer.Publish(A, 1);
        var writer = c.Open(false);
        var reader = c.Open(true);
        using (var stage = new ManualResetEventSlim())
        using (var inspected = new ManualResetEventSlim())
        using (var moved = new ManualResetEventSlim())
        using (var release = new ManualResetEventSlim())
        {
            int closes = 0;
            var task = Task.Run(() =>
            {
                int current = Thread.CurrentThread.ManagedThreadId;
                FileStream.AfterClose = delegate
                {
                    if (Thread.CurrentThread.ManagedThreadId != current) return;
                    if (++closes == 1)
                    {
                        stage.Set();
                        if (!inspected.Wait(5000)) throw new TimeoutException();
                    }
                    else if (closes == 2)
                    {
                        moved.Set();
                        if (!release.Wait(5000)) throw new TimeoutException();
                    }
                };
                try { writer.Replace(c.Writer, A, 1, B, 1); }
                finally { FileStream.AfterClose = null; }
            });
            try
            {
                Check(stage.Wait(5000));
                Marshal.FirstMissing = delegate
                {
                    inspected.Set();
                    Check(moved.Wait(5000));
                };
                Reject(() => reader.Read());
                Check(inspected.IsSet && moved.IsSet);
            }
            finally
            {
                Marshal.FirstMissing = null;
                inspected.Set();
                release.Set();
                Check(task.Wait(10000));
            }
            Check(reader.Read().SequenceEqual(B));
        }
    }

    static void Writers()
    {
        var c = new Case();
        int successes = 0, failures = 0;
        Parallel.For(0, 8, i =>
        {
            try
            {
                c.Open(false).Publish(i % 2 == 0 ? A : B, 1);
                Interlocked.Increment(ref successes);
            }
            catch (IOException) { Interlocked.Increment(ref failures); }
            catch (InvalidDataException) { Interlocked.Increment(ref failures); }
        });
        Check(successes == 1 && failures == 7);
        byte[] saved = c.Writer.Read();
        Check(saved.SequenceEqual(A) || saved.SequenceEqual(B));
        c.Writer.Resolve(saved, 1);
    }

    static int Main(string[] args)
    {
        try { return Run(args); }
        catch (Exception error)
        {
            Console.Error.WriteLine("checks=" + checks + " error=" + error.GetType().Name);
            foreach (StackFrame frame in new StackTrace(error, true).GetFrames())
                Console.Error.WriteLine(frame.GetMethod().Name + " " + frame.GetFileLineNumber());
            return 1;
        }
    }

    static int Run(string[] args)
    {
        string cwd = Directory.GetCurrentDirectory();
        if (cwd.IndexOf(@"\.local\", StringComparison.OrdinalIgnoreCase) < 0) return 1;
        if (args.Length == 2 && args[0] == "--replace")
        {
            Guid worker;
            int point = Int32.Parse(args[1]), step = 0;
            if (point < 1 || point > 7 || !Guid.TryParseExact(Path.GetFileName(cwd), "N", out worker) ||
                Directory.GetFileSystemEntries(".").Length != 0) return 1;
            var prior = new QualityPending(cwd, Archive, false);
            prior.Publish(A, 1);
            var next = new QualityPending(cwd, Archive, false);
            Action cut = delegate { if (++step == point) Environment.Exit(80 + point); };
            FileStream.AfterFlush = cut;
            FileStream.AfterClose = cut;
            next.Replace(prior, A, 1, B, 1);
            return 2;
        }
        if (args.Length == 2 && args[0] == "--interrupt")
        {
            Guid worker;
            int point = Int32.Parse(args[1]), step = 0;
            if (point < 1 || point > 5 || !Guid.TryParseExact(Path.GetFileName(cwd), "N", out worker) ||
                Directory.GetFileSystemEntries(".").Length != 0) return 1;
            var writer = new QualityPending(cwd, Archive, false);
            Action interrupt = delegate { if (++step == point) Environment.Exit(70 + point); };
            FileStream.AfterFlush = interrupt;
            writer.Publish(A, 1);
            FileStream.AfterClose = interrupt;
            writer.Resolve(A, 1);
            return 2;
        }
        if (args.Length > 0 && !args.SequenceEqual(new[] { "--links" })) return 1;
        Invalid();
        RoundTrip();
        Counts();
        Corruption();
        Replacement();
        Paths(args.Length == 1);
        Interruptions();
        ReplaceInterrupted();
        MovingRecord();
        Writers();
        Console.WriteLine("checks=" + checks);
        return 0;
    }
}
