// The test double supplies only independently allocated bytes and an expiry flag.
// The range parser, authorization, assembly, seeking and revocation are production code.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;

static class ResourceTests
{
    const int Block = 262144, Limit = 64 * 1024 * 1024;
    const string Prefix = "https://studio.invalid/sample/";
    const string Ticket = "0123456789abcdef0123456789abcdef";
    const string Url = Prefix + Ticket + ".mp4";
    static int checks;
    static string stage;

    static void Check(bool condition)
    {
        if (!condition) throw new InvalidOperationException();
        checks++;
    }

    static void Reject<T>(Action work) where T : Exception
    {
        try { work(); }
        catch (T) { checks++; return; }
        throw new InvalidOperationException();
    }

    static void Group(string name, Action run)
    {
        stage = name;
        int start = checks;
        run();
        Console.WriteLine(name + "=" + (checks - start));
    }

    static bool Open() { return true; }

    static SampleRange Entire(long size)
    {
        return SampleRange.Parse(new string[0], size);
    }

    static byte[] Bytes(long first, int length)
    {
        var data = new byte[length];
        for (int i = 0; i < length; i++) data[i] = (byte)((first + i) % 251 + 1);
        return data;
    }

    static byte[] Backing(SampleResource stream)
    {
        // Retain a test-only reference to check in-place erasure on all exit paths.
        const BindingFlags flags = BindingFlags.NonPublic | BindingFlags.Instance;
        var field = typeof(SampleResource).GetFields(flags).Single(f => f.FieldType == typeof(byte[]));
        return (byte[])field.GetValue(stream);
    }

    static bool Wiped(byte[] data)
    {
        for (int i = 0; i < data.Length; i++) if (data[i] != 0) return false;
        return true;
    }

    static void Authorization()
    {
        for (int bits = 0; bits < 8; bits++)
            Check(SampleResource.Authorized("GET", Url, Url, (bits & 1) != 0,
                (bits & 2) != 0, (bits & 4) != 0) == (bits == 7));
        foreach (var method in new[] { null, "", "HEAD", "get", "Get", "POST", "GET ", " GET", "GET\0" })
            Check(!SampleResource.Authorized(method, Url, Url, true, true, true));
        string other = Prefix + new string('f', 32) + ".mp4";
        Check(!SampleResource.Authorized("GET", Url, other, true, true, true));
        Check(SampleResource.Authorized("GET", other, other, true, true, true));
        foreach (var malformed in new[] {
            null, "", " ", Url + "\n", Url + "\0", Url + "?v", Url + "#", Url + "/", Url + ".js",
            " " + Url, Url.Replace("https:", "http:"), Url.Replace("studio.", "STUDIO."),
            Url.Replace("studio.", "example."), Url.Replace("studio.", "x@studio."),
            Url.Replace("invalid/", "invalid:443/"), Url.Replace("sample/", "sample//"),
            Url.Replace("sample/", "a/../sample/"), Url.Replace("/sample/", @"\sample\"),
            Url.Replace("/sample/", "/%73ample/"), Url.Replace(".mp4", ".MP4"),
            Url.Replace(".mp4", "amp4"), Prefix + Ticket.ToUpperInvariant() + ".mp4",
            Prefix + Ticket.Substring(1) + ".mp4", Prefix + Ticket + "1.mp4", Url.Replace("0", "０"),
            Url.Replace("0", "g"), Url.Replace("0", "-"), Url.Replace("0", "%30") })
        {
            Check(!SampleResource.Authorized("GET", malformed, Url, true, true, true));
            Check(!SampleResource.Authorized("GET", Url, malformed, true, true, true));
            Check(!SampleResource.Authorized("GET", malformed, malformed, true, true, true));
        }
    }

    static void Compare(SampleRange range, long first, int length)
    {
        var blocks = new List<byte[]>();
        long next = first;
        using (var stream = SampleResource.Load(range, (offset, count) => {
            Check(offset == next && count == Math.Min(Block, length - (next - first)));
            next += count;
            var bytes = Bytes(offset, count);
            blocks.Add(bytes);
            return bytes;
        }, Open))
        {
            Check(next == first + length && blocks.Count == (length + Block - 1) / Block);
            Check(blocks.All(Wiped));
            Check(stream.Length == length && stream.Position == 0);
            var result = new byte[length];
            int got = 0;
            while (got < length)
            {
                int n = stream.Read(result, got, Math.Min(60137, length - got));
                if (n <= 0) throw new EndOfStreamException();
                got += n;
            }
            Check(result.SequenceEqual(Bytes(first, length)));
            Check(stream.ReadByte() == -1);
        }
    }

    static void Ranges()
    {
        foreach (int length in new[] { 1, 2, Block - 1, Block, Block + 1, 3 * Block + 23 })
            Compare(Entire(length), 0, length);
        Compare(SampleRange.Parse(new[] { "bytes=0-0" }, 10), 0, 1);
        Compare(SampleRange.Parse(new[] { "bytes=9-" }, 10), 9, 1);
        Compare(SampleRange.Parse(new[] { "bytes=262143-262144" }, 400000), 262143, 2);
        Compare(SampleRange.Parse(new[] { "bytes=-524289" }, 700000), 175711, 524289);
        Compare(SampleRange.Parse(new[] { "bytes=10-9999999" }, 900000), 10, 899990);
        Compare(SampleRange.Parse(new[] { "bytes=4294967295-4294967297" }, 5000000001L), 4294967295L, 3);
        Compare(SampleRange.Parse(new[] { "bytes=-262145" }, long.MaxValue), long.MaxValue - 262145, 262145);
    }

    static void Limits()
    {
        int calls = 0;
        Func<long, int, byte[]> counted = (offset, count) => { calls++; return Bytes(offset, count); };
        Reject<ArgumentNullException>(() => SampleResource.Load(null, counted, Open));
        Reject<ArgumentNullException>(() => SampleResource.Load(Entire(1), null, Open));
        Reject<ArgumentNullException>(() => SampleResource.Load(Entire(1), counted, null));
        foreach (SampleRange bad in new[] { Entire(0), Entire(-1), Entire(Limit + 1), Entire(long.MaxValue),
            SampleRange.Parse(new[] { "bytes=0-67108864" }, 67108865),
            SampleRange.Parse(new[] { "bytes=1-0" }, 2), SampleRange.Parse(new[] { "bytes=2-" }, 2) })
            Reject<InvalidDataException>(() => SampleResource.Load(bad, counted, Open));
        Reject<OperationCanceledException>(() => SampleResource.Load(Entire(1), counted, () => false));
        Check(calls == 0);
        using (SampleResource stream = SampleResource.Load(Entire(Limit), counted, Open))
        {
            Check(calls == 256 && stream.Length == Limit);
            Check(stream.Seek(-1, SeekOrigin.End) == Limit - 1);
            Check(stream.ReadByte() == Bytes(Limit - 1, 1)[0]);
        }
        foreach (int delta in new[] { -1, 1 })
        {
            byte[] a = null, b = null;
            Reject<InvalidDataException>(() => SampleResource.Load(Entire(Block + 2), (first, length) =>
                first == 0 ? (a = Bytes(first, length)) : (b = Bytes(first, length + delta)), Open));
            Check(Wiped(a) && Wiped(b));
        }
        Reject<InvalidDataException>(() => SampleResource.Load(Entire(1), (o, n) => null, Open));
        byte[] firstBlock = null;
        Reject<EndOfStreamException>(() => SampleResource.Load(Entire(Block + 1), (first, length) => {
            if (first > 0) throw new EndOfStreamException();
            return firstBlock = Bytes(first, length);
        }, Open));
        Check(Wiped(firstBlock));
    }

    static void StreamApi()
    {
        using (SampleResource stream = SampleResource.Load(Entire(9), Bytes, Open))
        {
            var array = new byte[12];
            Check(stream.CanRead && stream.CanSeek && !stream.CanWrite);
            Check(stream.Read(array, 1, 0) == 0 && stream.Position == 0);
            Check(stream.Read(array, 1, 3) == 3 && stream.Position == 3 && array[0] == 0 && array[4] == 0);
            Check(stream.ReadByte() == 4);
            Check(stream.Seek(-2, SeekOrigin.Current) == 2 && stream.ReadByte() == 3);
            Check(stream.Seek(7, SeekOrigin.Begin) == 7);
            Check(stream.Read(array, 0, 12) == 2 && array[0] == 8 && array[1] == 9);
            Check(stream.Seek(0, SeekOrigin.End) == 9 && stream.Read(array, 0, 12) == 0);
            Check(stream.Seek(-9, SeekOrigin.End) == 0);
            stream.Position = 2;
            Check(stream.ReadAsync(array, 4, 5).GetAwaiter().GetResult() == 5);
            Check(array.Skip(4).Take(5).SequenceEqual(Bytes(2, 5)) && stream.Position == 7);
            Check(stream.ReadAsync(array, 0, 12, new CancellationToken(true)).IsCanceled);
            Check(stream.Position == 7);
            Reject<IOException>(() => stream.Seek(long.MinValue, SeekOrigin.Current));
            Reject<IOException>(() => stream.Seek(long.MaxValue, SeekOrigin.End));
            Reject<IOException>(() => stream.Seek(10, SeekOrigin.Begin));
            Reject<IOException>(() => stream.Seek(-10, SeekOrigin.End));
            Reject<ArgumentException>(() => stream.Seek(0, (SeekOrigin)99));
            Reject<ArgumentOutOfRangeException>(() => stream.Position = -1);
            Reject<ArgumentOutOfRangeException>(() => stream.Position = long.MaxValue);
            Reject<ArgumentNullException>(() => stream.Read(null, 0, 0));
            Reject<ArgumentOutOfRangeException>(() => stream.Read(array, -1, 1));
            Reject<ArgumentOutOfRangeException>(() => stream.Read(array, 0, -1));
            Reject<ArgumentException>(() => stream.Read(array, int.MaxValue, 1));
            Reject<ArgumentException>(() => stream.Read(array, 5, int.MaxValue));
            Reject<NotSupportedException>(() => stream.Write(array, 0, 0));
            Reject<NotSupportedException>(() => stream.SetLength(3));
            stream.Flush();
            Check(stream.Position == 7 && stream.ReadByte() == 8);
            stream.Position = 0;
            using (var copy = new MemoryStream())
            {
                stream.CopyToAsync(copy, 4).GetAwaiter().GetResult();
                Check(copy.ToArray().SequenceEqual(Bytes(0, 9)));
            }
        }
    }

    static void Revocation()
    {
        byte[] pending = null;
        bool active = true;
        int seen = 0;
        Reject<OperationCanceledException>(() => SampleResource.Load(Entire(Block * 3), (first, length) => {
            if (++seen == 2) active = false;
            return pending = Bytes(first, length);
        }, () => active));
        Check(seen == 2 && Wiped(pending));

        // Withdrawal after assembly, once the last scratch block is erased.
        pending = null;
        Reject<OperationCanceledException>(() => SampleResource.Load(Entire(7),
            (o, n) => pending = Bytes(o, n), () => pending == null || !Wiped(pending)));
        Check(Wiped(pending));
        pending = null;
        Reject<EndOfStreamException>(() => SampleResource.Load(Entire(7),
            (o, n) => pending = Bytes(o, n), () => {
                if (pending != null) throw new EndOfStreamException();
                return true;
            }));
        Check(Wiped(pending));

        for (int i = 0; i < 3; i++)
        {
            active = true;
            var stream = SampleResource.Load(Entire(32), Bytes, () => active);
            byte[] buffer = Backing(stream);
            Check(buffer.SequenceEqual(Bytes(0, 32)));
            if (i == 0) stream.Dispose();
            if (i == 1) stream.Revoke();
            if (i == 2) active = false;
            Reject<ObjectDisposedException>(() => stream.ReadByte());
            active = true;
            Check(!stream.CanRead && !stream.CanSeek && Wiped(buffer));
            Reject<ObjectDisposedException>(() => stream.Seek(0, SeekOrigin.Begin));
            Reject<ObjectDisposedException>(() => stream.ReadAsync(new byte[1], 0, 1).GetAwaiter().GetResult());
            Reject<ObjectDisposedException>(() => { var length = stream.Length; });
            Reject<ObjectDisposedException>(() => { var at = stream.Position; });
            Reject<ObjectDisposedException>(() => stream.Position = 0);
            stream.Revoke();
            stream.Dispose();
        }

        // A callback that revokes while the host copies into its destination must
        // suppress the reply and erase the copied span, preserving adjacent bytes.
        var destination = Enumerable.Repeat((byte)99, 10).ToArray();
        using (var stream = SampleResource.Load(Entire(8), Bytes, () => destination[1] == 99))
        {
            var content = Backing(stream);
            Reject<ObjectDisposedException>(() => stream.Read(destination, 1, 8));
            Check(destination[0] == 99 && destination[9] == 99 && Wiped(destination.Skip(1).Take(8).ToArray()));
            Check(Wiped(content));
        }

        using (var source = new CancellationTokenSource())
        {
            var output = new byte[8];
            using (var stream = SampleResource.Load(Entire(8), Bytes, () => {
                if (output[0] != 0) source.Cancel();
                return true;
            }))
            {
                Check(stream.ReadAsync(output, 0, 8, source.Token).IsCanceled);
                Check(Wiped(output) && stream.Position == 0 && stream.ReadByte() == 1);
            }
        }

        bool fault = false;
        using (var stream = SampleResource.Load(Entire(7), Bytes, () => {
            if (fault) throw new EndOfStreamException();
            return true;
        }))
        {
            var content = Backing(stream);
            fault = true;
            Reject<EndOfStreamException>(() => stream.ReadByte());
            fault = false;
            Check(Wiped(content) && !stream.CanRead);
            Reject<ObjectDisposedException>(() => stream.ReadByte());
        }
    }

    static void Concurrency()
    {
        using (var entered = new ManualResetEventSlim())
        using (var resume = new ManualResetEventSlim())
        {
            int generation = 1, calls = 0;
            var worker = Task.Run(() => SampleResource.Load(Entire(2 * Block + 1), (o, n) => {
                if (++calls == 2)
                {
                    entered.Set();
                    if (!resume.Wait(5000)) throw new TimeoutException();
                }
                return Bytes(o, n);
            }, () => Volatile.Read(ref generation) == 1));
            Check(entered.Wait(5000));
            Volatile.Write(ref generation, 2);
            resume.Set();
            Reject<OperationCanceledException>(() => worker.GetAwaiter().GetResult());
            Check(calls == 2);
        }

        // Force the validity transition while Read holds the stream lock.
        using (var started = new ManualResetEventSlim())
        using (var resume = new ManualResetEventSlim())
        {
            bool reading = false;
            int lease = 1;
            using (var stream = SampleResource.Load(Entire(Block), Bytes, () => {
                bool ok = Volatile.Read(ref lease) == 1;
                if (reading)
                {
                    started.Set();
                    if (!resume.Wait(5000)) throw new TimeoutException();
                }
                return ok;
            }))
            {
                reading = true;
                var dst = new byte[Block];
                var backing = Backing(stream);
                var read = Task.Run(() => stream.ReadAsync(dst, 0, dst.Length));
                Check(started.Wait(5000));
                Volatile.Write(ref lease, 2);
                var release = Task.Run(() => stream.Revoke());
                resume.Set();
                Reject<ObjectDisposedException>(() => read.GetAwaiter().GetResult());
                Check(release.Wait(5000));
                Check(Wiped(backing) && Wiped(dst));
            }
        }

        // Trigger Revoke itself just after the copy, without changing the
        // external validity callback. The new flag must win the race.
        using (var copied = new ManualResetEventSlim())
        using (var resume = new ManualResetEventSlim())
        {
            var buffer = new byte[32];
            using (var stream = SampleResource.Load(Entire(32), Bytes, () => {
                if (buffer[0] != 0)
                {
                    copied.Set();
                    if (!resume.Wait(5000)) throw new TimeoutException();
                }
                return true;
            }))
            {
                var backing = Backing(stream);
                var read = Task.Run(() => stream.Read(buffer, 0, buffer.Length));
                Check(copied.Wait(5000));
                var release = Task.Run(() => stream.Revoke());
                bool visible = SpinWait.SpinUntil(() => !stream.CanRead, 5000);
                resume.Set();
                Check(visible);
                Reject<ObjectDisposedException>(() => read.GetAwaiter().GetResult());
                Check(release.Wait(5000));
                Check(Wiped(buffer) && Wiped(backing));
            }
        }

        // Simultaneous reads serialize. All chunks must be unique.
        using (var stream = SampleResource.Load(Entire(128), Bytes, Open))
        {
            var output = new byte[128];
            Parallel.For(0, 128, i => {
                if (stream.Read(output, i, 1) != 1) throw new EndOfStreamException();
            });
            Check(output.OrderBy(b => b).SequenceEqual(Bytes(0, 128)));
            var backing = Backing(stream);
            Parallel.For(0, 128, i => {
                if ((i & 1) == 0) stream.Dispose();
                else stream.Revoke();
            });
            Check(Wiped(backing) && !stream.CanRead);
        }
    }

    static int Main()
    {
        CultureInfo.CurrentCulture = CultureInfo.InvariantCulture;
        try
        {
            Group("authorization", Authorization);
            Group("ranges", Ranges);
            Group("limits", Limits);
            Group("stream", StreamApi);
            Group("revocation", Revocation);
            Group("concurrency", Concurrency);
            Console.WriteLine("checks=" + checks);
            return 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine("failed={0}/{1}/{2}", stage, checks + 1, error.GetType().Name);
            return 1;
        }
    }
}
