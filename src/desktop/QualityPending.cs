using Microsoft.Win32.SafeHandles;
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

// One immutable request per workspace and archive. The caller owns the archive
// writer lock, validates the complete protocol and decides when lookup is final.
// Disk state can only authorize a lookup, never a replay of quality.save.
internal sealed class QualityPending
{
    const int CountOffset = 4 + 32, Header = CountOffset + 4, Digest = 32, Limit = 2048;
    static readonly object publication = new object();
    readonly string work, workId, folder, active, stage, pending;
    readonly bool readOnly;
    readonly byte[] header;
    readonly Regex envelope;
    string folderId, observed;
    internal int Recordings { get; private set; }

    internal QualityPending(string work, string archiveId, bool readOnly)
    {
        if (!Regex.IsMatch(archiveId ?? "", @"\A[0-9a-f]{32}\z") ||
            !Regex.IsMatch(work ?? "", @"\A[A-Za-z]:\\[^:/<>""|?*\x00-\x1f]+\z"))
            throw new InvalidDataException();
        foreach (string part in work.Substring(3).Split('\\'))
            if (part.Length == 0 || part.EndsWith(".", StringComparison.Ordinal) ||
                part.EndsWith(" ", StringComparison.Ordinal) ||
                Regex.IsMatch(part, @"\A(?i:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³]) *(?:\.|\z)"))
                throw new InvalidDataException();
        this.work = work;
        this.readOnly = readOnly;
        folder = Path.Combine(work, "quality-pending");
        stage = Path.Combine(folder, archiveId + ".stage");
        pending = Path.Combine(folder, archiveId + ".pending");
        // Keep the witness outside the directory it protects. Moving the
        // entire directory aside must not make a restart look like first use.
        active = Path.Combine(work, "quality-pending-" + archiveId + ".active");
        header = Encoding.ASCII.GetBytes("RLQ2" + archiveId);
        envelope = new Regex(@"\A\{""v"":1,""op"":""quality\.save"",""id"":""[0-9a-f]{32}"",""archive"":""" +
            archiveId + @""",""rev"":[1-9][0-9]{0,11},""body"":\{[a-zA-Z0-9"",:{}-]+\}\}\n\z");
        using (var pins = new Pins())
        {
            workId = pins.Work(work);
            folderId = pins.Directory(folder);
        }
    }

    void Validate(byte[] request, int recordings)
    {
        if (recordings <= 0 || request == null || request.Length > Limit ||
            !envelope.IsMatch(Encoding.ASCII.GetString(request)))
            throw new InvalidDataException();
    }

    [StructLayout(LayoutKind.Sequential)]
    struct FileInfoNative
    {
        internal uint Flags;
        internal System.Runtime.InteropServices.ComTypes.FILETIME Created, Accessed, Modified;
        internal uint Volume, SizeHigh, SizeLow, Links, High, Low;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern SafeFileHandle CreateFileW(string name, uint access, FileShare share,
        IntPtr security, FileMode mode, uint flags, IntPtr template);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CreateDirectoryW(string name, IntPtr security);

    [DllImport("kernel32.dll")]
    static extern bool GetFileInformationByHandle(SafeFileHandle file, out FileInfoNative info);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool SetFileInformationByHandle(SafeFileHandle file, int kind, byte[] buffer, int length);

    static IOException Failure(int error)
    {
        return new IOException("Win32 " + error.ToString(System.Globalization.CultureInfo.InvariantCulture));
    }

    static string Identity(SafeFileHandle file, bool directory)
    {
        FileInfoNative info;
        const uint Directory = 0x10, Reparse = 0x400, Offline = 0x1000, Recall = 0x440000;
        if (!GetFileInformationByHandle(file, out info) ||
            (info.Flags & (Reparse | Offline | Recall)) != 0 ||
            ((info.Flags & Directory) != 0) != directory || (!directory && info.Links != 1))
            throw new InvalidDataException();
        return info.Volume.ToString("X8") + info.High.ToString("X8") + info.Low.ToString("X8");
    }

    static SafeFileHandle Acquire(string name, bool directory, bool exclusive, bool create)
    {
        const uint Traverse = 0x20, Delete = 0x10000, Read = 0x80000000, Write = 0x40000000;
        const uint OpenReparse = 0x00200000, Backup = 0x02000000, NoRecall = 0x00100000;
        uint access = directory ? Traverse : Read | (exclusive ? Delete : 0) | (create ? Write : 0);
        // NTFS opens the target parent to rename a file. Pin directories
        // against deletion or replacement while allowing this metadata write.
        FileShare share = directory ? FileShare.ReadWrite : (exclusive ? FileShare.None : FileShare.Read);
        var handle = CreateFileW(name, access, share, IntPtr.Zero, create ? FileMode.CreateNew : FileMode.Open,
            OpenReparse | NoRecall | (directory ? Backup : 0), IntPtr.Zero);
        if (!handle.IsInvalid) return handle;
        int error = Marshal.GetLastWin32Error();
        handle.Dispose();
        if (!create && error == 2) return null;
        throw Failure(error);
    }

    sealed class Pins : IDisposable
    {
        readonly Stack<SafeFileHandle> held = new Stack<SafeFileHandle>();

        internal string Directory(string path)
        {
            var handle = Acquire(path, true, false, false);
            if (handle == null) return null;
            held.Push(handle);
            return Identity(handle, true);
        }

        internal string Work(string path)
        {
            string root = path.Substring(0, 3), id = null;
            var drive = new DriveInfo(root);
            if (drive.DriveType != DriveType.Fixed || drive.DriveFormat != "NTFS")
                throw new InvalidDataException();
            foreach (string part in path.Substring(3).Split('\\'))
            {
                root = Path.Combine(root, part);
                id = Directory(root);
                if (id == null) throw new IOException();
            }
            return id;
        }

        public void Dispose()
        {
            while (held.Count != 0) held.Pop().Dispose();
        }
    }

    static FileStream Open(string path, bool exclusive, bool create)
    {
        var handle = Acquire(path, false, exclusive, create);
        if (handle == null) return null;
        try
        {
            Identity(handle, false);
            return new FileStream(handle, create ? FileAccess.ReadWrite : FileAccess.Read);
        }
        catch
        {
            handle.Dispose();
            throw;
        }
    }

    string BindFolder(Pins pins, bool create)
    {
        string parent = pins.Directory(folder);
        if (parent == null && create && folderId == null)
        {
            if (!CreateDirectoryW(folder, IntPtr.Zero))
            {
                int error = Marshal.GetLastWin32Error();
                if (error != 183) throw Failure(error);
            }
            parent = pins.Directory(folder);
            if (parent == null) throw new IOException();
        }
        if (folderId != null && parent != folderId) throw new InvalidDataException();
        folderId = parent;
        return parent;
    }

    static byte[] ReadBytes(FileStream file, int limit)
    {
        long size = file.Length;
        if (size <= 0 || size > limit) throw new InvalidDataException();
        var data = new byte[(int)size];
        file.Position = 0;
        for (int offset = 0; offset < data.Length; )
        {
            int n = file.Read(data, offset, data.Length - offset);
            if (n <= 0) throw new EndOfStreamException();
            offset += n;
        }
        if (file.Length != size) throw new InvalidDataException();
        return data;
    }

    static void Verify(byte[] actual, byte[] expected)
    {
        if (actual.Length != expected.Length) throw new InvalidDataException();
        for (int i = 0; i < actual.Length; ++i)
            if (actual[i] != expected[i]) throw new InvalidDataException();
    }

    static void FlushAndCheck(FileStream file, byte[] data)
    {
        file.Flush(true);
        Verify(ReadBytes(file, data.Length), data);
        Identity(file.SafeFileHandle, false);
    }

    static void WriteNew(FileStream file, byte[] data)
    {
        try
        {
            file.Write(data, 0, data.Length);
            FlushAndCheck(file, data);
        }
        catch (IOException)
        {
            // Only an empty object created exclusively by this call is
            // disposable. Never remove partial writes or pre-existing files.
            if (file.Length == 0) Remove(file);
            throw;
        }
    }

    // Bind each digest to the inspected NTFS objects without writing paths,
    // volume serials or file indices into the record. This detects a copied
    // file even if all of its bytes match. It is not an authentication key.
    static byte[] Hash(string identity, byte[] data, int count)
    {
        byte[] input = Encoding.ASCII.GetBytes(identity);
        Array.Resize(ref input, input.Length + count);
        Buffer.BlockCopy(data, 0, input, input.Length - count, count);
        using (var sha = SHA256.Create()) return sha.ComputeHash(input);
    }

    byte[] Record(string id, byte[] request, int recordings, byte[] previous = null)
    {
        int start = Header + (previous == null ? 0 : Digest);
        byte[] data = new byte[start + request.Length + Digest];
        header.CopyTo(data, 0);
        // quality.save omits the original count. Bind it to the exact request
        // and both digests as a little-endian Int32 on the Windows x64 host.
        BitConverter.GetBytes(recordings).CopyTo(data, CountOffset);
        if (previous != null)
        {
            data[3] = (byte)'3';
            previous.CopyTo(data, Header);
        }
        request.CopyTo(data, start);
        Hash(id, data, data.Length - Digest).CopyTo(data, data.Length - Digest);
        return data;
    }

    static byte[] Witness(FileStream guard, byte[] data)
    {
        return Hash("RLA1" + Identity(guard.SafeFileHandle, false), data, data.Length);
    }

    // FILE_RENAME_INFO. ReplaceIfExists and RootDirectory remain zero. The
    // source handle denies writers and deleters until the last verification.
    static void Rename(FileStream file, string target)
    {
        byte[] name = Encoding.Unicode.GetBytes(target);
        int offset = IntPtr.Size * 2;
        byte[] info = new byte[offset + 4 + name.Length + 2];
        BitConverter.GetBytes(name.Length).CopyTo(info, offset);
        name.CopyTo(info, offset + 4);
        if (!SetFileInformationByHandle(file.SafeFileHandle, 3, info, info.Length))
            throw Failure(Marshal.GetLastWin32Error());
    }

    static void Remove(FileStream file)
    {
        Identity(file.SafeFileHandle, false);
        if (!SetFileInformationByHandle(file.SafeFileHandle, 4, new byte[] { 1 }, 1))
            throw Failure(Marshal.GetLastWin32Error());
    }

    internal void Publish(byte[] request, int recordings)
    {
        if (readOnly) throw new IOException();
        Validate(request, recordings);
        // The host owns the interprocess archive writer lock. Keep competing
        // confirmations in this host outside the absent-to-stage interval.
        lock (publication)
        using (var pins = new Pins())
        {
            if (pins.Work(work) != workId) throw new InvalidDataException();
            using (var guard = Open(active, false, false))
                if (guard != null) throw new IOException();
            string parent = BindFolder(pins, true);
            using (var old = Open(pending, false, false))
                if (old != null) throw new IOException();
            using (var file = Open(stage, true, true))
            {
                string id = workId + parent + Identity(file.SafeFileHandle, false);
                byte[] data = Record(id, request, recordings);
                WriteNew(file, data);
                using (var guard = Open(active, true, true))
                {
                    byte[] proof = Witness(guard, data);
                    WriteNew(guard, proof);
                    Rename(file, pending);
                    FlushAndCheck(file, data);
                    // The rename releases the stage name. Fail closed on a
                    // conflicting record while we still hold both originals.
                    using (var conflict = Open(stage, false, false))
                        if (conflict != null) throw new InvalidDataException();
                    observed = id;
                    Recordings = recordings;
                }
            }
        }
    }

    // The normal record and witness stay unchanged. A replacement binds the
    // predecessor's exact bytes (including its NTFS identity digest).
    static byte[] Fingerprint(byte[] data)
    {
        using (var sha = SHA256.Create()) return sha.ComputeHash(data);
    }

    // An absent root marker and absent directory entries may come from
    // different points of *multiple* transfers. Only the all-empty result
    // requires a second snapshot serialized with the naming transition.
    sealed class TransferLock : IDisposable
    {
        readonly Mutex mutex;

        internal TransferLock(string workId, byte[] header)
        {
            var key = Hash("transfer:" + workId, header, header.Length);
            mutex = new Mutex(false, @"Global\RallyLens.Quality." + BitConverter.ToString(key));
            try
            {
                if (!mutex.WaitOne(0)) throw new IOException();
            }
            catch (AbandonedMutexException)
            {
                // We own the mutex now. The records must still pass every
                // ordinary identity and content check under this handle.
            }
            catch
            {
                mutex.Dispose();
                throw;
            }
        }

        public void Dispose()
        {
            try { mutex.ReleaseMutex(); }
            finally { mutex.Dispose(); }
        }
    }

    sealed class Entry
    {
        internal readonly FileStream File;
        internal readonly string Id;
        internal readonly byte[] Data, Request, Previous;
        internal readonly int Count;

        internal Entry(FileStream file, string id, byte[] data, byte[] request, int count, byte[] previous)
        {
            File = file;
            Id = id;
            Data = data;
            Request = request;
            Count = count;
            Previous = previous;
        }
    }

    Entry Load(FileStream file, string parent)
    {
        string id = workId + parent + Identity(file.SafeFileHandle, false);
        byte[] data = ReadBytes(file, Header + Limit + 2 * Digest);
        if (data.Length <= Header + Digest) throw new InvalidDataException();
        int count = BitConverter.ToInt32(data, CountOffset);
        byte[] previous = null;
        int start = Header;
        if (data[3] == (byte)'3')
        {
            start += Digest;
            if (data.Length <= start + Digest) throw new InvalidDataException();
            previous = new byte[Digest];
            Buffer.BlockCopy(data, Header, previous, 0, Digest);
        }
        byte[] request = new byte[data.Length - start - Digest];
        Buffer.BlockCopy(data, start, request, 0, request.Length);
        Validate(request, count);
        Verify(data, Record(id, request, count, previous));
        return new Entry(file, id, data, request, count, previous);
    }

    internal byte[] Read()
    {
        Recordings = 0;
        return Inspect(null, 0, null, 0, null);
    }

    internal void Resolve(byte[] request, int recordings)
    {
        if (readOnly) throw new IOException();
        Validate(request, recordings);
        lock (publication) Inspect(request, recordings, null, 0, null);
    }

    // Carry forward the identity actually inspected by the prior lookup.
    internal void Replace(QualityPending prior, byte[] request, int recordings, byte[] next, int count,
                          Action beginSwitch = null)
    {
        if (readOnly || prior.readOnly || prior.observed == null || observed != null ||
            prior.active != active || prior.workId != workId || prior.folderId != folderId ||
            count < recordings) throw new IOException();
        Validate(request, recordings);
        Validate(next, count);
        lock (publication)
        {
            observed = prior.observed;
            Inspect(request, recordings, next, count, beginSwitch);
        }
    }

    void RetireToStage(Entry entry, FileStream final, FileStream guard, FileStream temp)
    {
        if (entry.File == guard)
        {
            // Interrupted replacement. We already verified every surviving
            // predecessor byte, and the new request remains at the root.
            if (temp != null)
            {
                Remove(temp);
                temp.Dispose();
            }
            Rename(guard, stage);
        }
        else
        {
            if (final != null) Rename(final, stage);
            if (guard != null)
            {
                Remove(guard);
                guard.Dispose();
            }
        }
    }

    void Switch(Entry old, string parent, FileStream final, FileStream guard, FileStream temp,
                byte[] next, int count, Action beginSwitch)
    {
        string token = Guid.NewGuid().ToString("N") + ".prepare";
        using (var transition = new TransferLock(workId, header))
        using (var file = Open(Path.Combine(folder, token), true, true))
        using (var proof = Open(Path.Combine(work, "quality-" + token), true, true))
        {
            string id = workId + parent + Identity(file.SafeFileHandle, false);
            byte[] data = Record(id, next, count, Fingerprint(old.Data));
            WriteNew(file, data);
            byte[] witness = Witness(proof, data);
            WriteNew(proof, witness);
            if (beginSwitch != null) beginSwitch();
            RetireToStage(old, final, guard, temp);
            // Before this rename a restart finds the old stage. After it, the
            // root record alone proves the successor, including its predecessor.
            Rename(file, active);
            FlushAndCheck(file, data);
            Remove(old.File);
            old.File.Dispose();
            Rename(file, stage);
            Rename(proof, active);
            FlushAndCheck(proof, witness);
            Rename(file, pending);
            FlushAndCheck(file, data);
            using (var conflict = Open(stage, false, false))
                if (conflict != null) throw new InvalidDataException();
            observed = id;
            Recordings = count;
        }
    }

    byte[] Inspect(byte[] expected, int expectedCount, byte[] next, int count, Action beginSwitch)
    {
        bool clear = expected != null;
        using (var pins = new Pins())
        {
            if (pins.Work(work) != workId) throw new InvalidDataException();
            string parent = BindFolder(pins, false);
            using (var guard = Open(active, clear, false))
            using (var final = parent == null ? null : Open(pending, clear, false))
            using (var temp = parent == null ? null : Open(stage, clear, false))
            {
                Entry entry;
                if (guard != null && guard.Length != Digest)
                {
                    if (parent == null || final != null) throw new InvalidDataException();
                    entry = Load(guard, parent);
                    if (entry.Previous == null) throw new InvalidDataException();
                    if (temp != null) Verify(Fingerprint(Load(temp, parent).Data), entry.Previous);
                }
                else
                {
                    if (final == null && temp == null)
                    {
                        if (clear || guard != null) throw new InvalidDataException();
                        // Another process may have moved a stage to the root
                        // between our first root probe and the stage probe.
                        // Recheck in publication order, including the last rename.
                        using (var transition = new TransferLock(workId, header))
                        using (var moving = Open(active, false, false))
                        using (var staging = parent == null ? null : Open(stage, false, false))
                        using (var published = parent == null ? null : Open(pending, false, false))
                            if (moving != null || staging != null || published != null) throw new IOException();
                        return null;
                    }
                    if (final != null && (guard == null || temp != null)) throw new InvalidDataException();
                    entry = Load(final ?? temp, parent);
                    if (guard != null) Verify(ReadBytes(guard, Digest), Witness(guard, entry.Data));
                }
                if (clear)
                {
                    Verify(entry.Request, expected);
                    if (entry.Count != expectedCount || (observed != null && observed != entry.Id))
                        throw new InvalidDataException();
                    if (next != null)
                        Switch(entry, parent, final, guard, temp, next, count, beginSwitch);
                    else
                    {
                        RetireToStage(entry, final, guard, temp);
                        Remove(entry.File);
                        observed = null;
                        Recordings = 0;
                    }
                }
                else
                {
                    observed = entry.Id;
                    Recordings = entry.Count;
                }
                return entry.Request;
            }
        }
    }
}
