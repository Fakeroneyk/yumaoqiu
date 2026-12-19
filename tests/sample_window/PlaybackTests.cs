using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Threading;

sealed class PlaybackTests : SynchronizationContext
{
    readonly BlockingCollection<Action> queue = new BlockingCollection<Action>();
    readonly List<string> messages = new List<string>();
    readonly StatusReply status = new StatusReply { ArchiveId = new string('a', 32), Revision = 1,
        RecordingCount = 1, Ok = true, ReadOnly = true, Json = "" };
    readonly string fp = new string('b', 64);
    readonly int ui = Thread.CurrentThread.ManagedThreadId;
    readonly ManualResetEventSlim gate = new ManualResetEventSlim(false);
    readonly ManualResetEventSlim started = new ManualResetEventSlim(false);
    int inCall, failures, done, reads;
    long now;
    bool advance;
    long Clock()
    {
        if (advance && ui == Thread.CurrentThread.ManagedThreadId)
            return Interlocked.Add(ref now, 2) - 2;
        return Interlocked.Read(ref now);
    }
    string fault, throwOn;
    SamplePlayback play;

    static void Check(bool ok, string name)
    {
        if (!ok) throw new InvalidDataException(name);
    }

    public override void Post(SendOrPostCallback callback, object state)
    {
        queue.Add(() => callback(state));
    }

    void Wait(Func<bool> condition)
    {
        var watch = Stopwatch.StartNew();
        while (!condition())
        {
            Action job;
            if (queue.TryTake(out job, 10)) job();
            Check(watch.ElapsedMilliseconds < 5500, "timeout");
        }
    }

    void Commands()
    {
        foreach (string input in new[] { null, "", "library.sample:1:1:0", "library.sample:2:1:01",
            "library.sample:2:1:+1", "library.sample:2:1:9007199254740992", "library.sample:2:1:End",
            "library.sample:2147483648:1:end", "library.dismiss:1:", "library.release:2:3",
            "library.frame:2:1:1200001", "library.frame:2:1:-1", "library.frame:2:0:1",
            "library.frame:3:1:1\n", "library.frame:2:1:٠", "library.sample:9:1:file", "library.sample:9:١:0" })
            Check(SampleAction.Parse(input) == null, "reject command");
        foreach (string input in new[] { "library.sample:2:1:0", "library.sample:3:2:9007199254740991",
            "library.sample:2147483647:1:end", "library.frame:3:1:1200000", "library.frame:2:3:0",
            "library.dismiss:3", "library.release:2" })
            Check(SampleAction.Parse(input) != null, "command");
        Console.WriteLine("commands");
    }

    LibraryReply Library(string op, string id, StatusReply archive, string body)
    {
        if (op == "verify") return new LibraryReply { State = "running", Phase = "waiting", Revision = 1 };
        if (op == "cancel") return new LibraryReply { State = "cancelled", Revision = 1 };
        var r = new LibraryReply { Revision = 1, Count = 1, Matched = 1, Fingerprint = fp,
            State = "inspected", Mode = "reference", Codec = "h264", Width = 320, Height = 180,
            Frames = 300, DurationMs = 10000, Stream = 1, Rotation = "0" };
        if (op == "progress") r.State = "verified";
        r.Rows.Add(new LibraryRow { Name = "file", Fingerprint = fp, Mode = r.Mode, Size = 1,
            Labels = new CatalogLabels { Session = "", Opponent = "", Goal = "" } });
        return r;
    }

    void Binding()
    {
        string stamp;
        long stream;
        var imports = new ImportController(Library, () => null, () => true, m => messages.Add(m),
            b => {}, () => failures++);
        imports.Open(status);
        Wait(() => !imports.Busy);
        imports.Handle("library.find:1:0:::");
        Wait(() => !imports.Busy);
        Check(!imports.TryPlayback(3, 2, out stamp, out stream), "no inspection");
        imports.Handle("library.inspect:4:1:0");
        Wait(() => !imports.Busy);
        Check(!imports.TryPlayback(5, 2, out stamp, out stream), "wrong inspection");
        Check(imports.TryPlayback(6, 4, out stamp, out stream) && stamp == fp && stream == 1, "binding");
        Check(!imports.TryPlayback(6, 4, out stamp, out stream), "replay");
        imports.DismissInspection(2);
        Check(imports.TryPlayback(7, 4, out stamp, out stream), "old dismissal");
        Check(!imports.TryPlayback(8, 4, out stamp, out stream, true), "busy");
        Check(!imports.TryPlayback(8, 4, out stamp, out stream), "busy replay");
        Check(imports.TryPlayback(9, 4, out stamp, out stream), "new request");
        status.Revision++;
        Check(!imports.TryPlayback(10, 4, out stamp, out stream), "revision");
        status.Revision--;
        imports.DismissInspection(4);
        Check(!imports.TryPlayback(11, 4, out stamp, out stream), "dismissal");
        imports.Handle("library.inspect:12:1:0");
        Wait(() => !imports.Busy);
        imports.Handle("library.find:13:0:::");
        Wait(() => !imports.Busy);
        Check(!imports.TryPlayback(14, 12, out stamp, out stream) && failures == 0, "new page");
        imports.Handle("library.verify:15:13:0");
        imports.DismissInspection(15);
        Wait(() => !imports.Busy);
        Check(Seen("\"verified\"") && !Seen("\"cancelled\""), "unrelated verification");
        string waiting = null;
        foreach (string old in new[] { "library.stop:13", "library.cancel", "library.find:1:0:::",
            "library.inspect:10:1:0", "library.locate:14:1:0" })
            Check(!imports.DeferDuringPlayback(old, ref waiting) && waiting == null, "old stop");
        foreach (string next in new[] { "library.inspect:16:13:0", "library.locate:17:13:0" })
        {
            Check(imports.DeferDuringPlayback(next, ref waiting) && waiting == next, "defer");
            Check(!imports.DeferDuringPlayback("library.stop:13", ref waiting) && waiting == next, "wrong target");
            var id = next.Split(':')[1];
            Check(!imports.DeferDuringPlayback("library.stop:" + id, ref waiting) && waiting == null &&
                Seen("\"seq\":" + id + ",\"state\":\"cancelled\""), "stop deferred");
        }
        Console.WriteLine("binding");
    }

    SampleReply Pipe(SampleRequest q)
    {
        Check(ui != Thread.CurrentThread.ManagedThreadId && Interlocked.Increment(ref inCall) == 1, "pipe");
        try
        {
            if (q.Command == fault)
            {
                started.Set();
                Check(gate.Wait(3500), "release");
            }
            switch (q.Command)
            {
                case "open": return new SampleReply(q, "running");
                case "close": return new SampleReply(q, "closed");
                case "poll":
                    if (fault == "stale") return new SampleReply("STALE", "stale", true);
                    return new SampleReply(q, 262146, 300, fault == "wrong" ? 2 : 1, 60000, 660000, 60000);
                case "frame": return new SampleReply(q, 60000 + q.Ticks / 4000 * 2000);
                case "read":
                    reads++;
                    if (fault == "late" && reads == 2) return new SampleReply("STALE", "stale", true);
                    var data = new byte[q.Count];
                    for (int i = 0; i < q.Count; i++) data[i] = (byte)((q.Offset + i) % 255);
                    return new SampleReply(q, data);
                default: throw new InvalidDataException("command");
            }
        }
        finally { Interlocked.Decrement(ref inCall); }
    }

    bool Seen(string text) { return messages.Exists(m => m.Contains(text)); }
    void Begin(string error = null, Func<SampleRequest,SampleReply> exchange = null,
        Func<long> clock = null, Func<bool> active = null)
    {
        done = reads = failures = 0;
        now = 1;
        fault = error;
        gate.Reset();
        started.Reset();
        messages.Clear();
        play = new SamplePlayback(SampleAction.Parse("library.sample:5:4:1001"), status, fp, 1,
            exchange ?? Pipe, clock ?? Clock, active ?? (() => true),
            m => {
                Check(ui == Thread.CurrentThread.ManagedThreadId, "thread");
                if (throwOn != null && m.Contains(throwOn)) throw new InvalidOperationException();
                messages.Add(m);
            },
            () => {
                if (throwOn == "complete") throw new InvalidOperationException();
                done++;
            }, () => failures++);
        play.Start();
        if (error == null) Wait(() => Seen("\"ready\""));
    }

    void Playing()
    {
        Begin();
        Check(Seen("\"preparing\"") && !Seen(fp) && Seen("\"startTicks\":\"60000\""), "ready");
        int completions = 0;
        Stream saved = null;
        play.Request(new string[0], (range, stream) => {
            Check(range.Status == 200 && stream.Length == range.Length, "length");
            stream.Seek(262143, SeekOrigin.Begin);
            Check(stream.ReadByte() == 262143 % 255 && stream.ReadByte() == 262144 % 255, "data");
            saved = stream;
            completions++;
        });
        Wait(() => completions == 1);
        Check(reads == 2, "chunks");
        play.Request(new[] { "bytes=0-1", "bytes=-1" }, (r, s) => {
            Check(r.Status == 416 && s == null, "range"); completions++;
        });
        Wait(() => completions == 2);
        play.Frame(SampleAction.Parse("library.frame:5:1:600000"));
        Wait(() => Seen("\"pts\":\"360000\""));
        play.Frame(SampleAction.Parse("library.frame:5:1:900000"));
        play.Frame(SampleAction.Parse("library.frame:4:2:4000"));
        play.Cancel(null);
        Wait(() => done == 1);
        Check(Seen("\"closed\"") && !Seen("900000") && !Seen("\"serial\":2") && failures == 0, "closed");
        Check(!saved.CanRead, "revoked");
        Console.WriteLine("playing");
    }

    void Revoke()
    {
        Begin("open");
        Wait(() => started.IsSet);
        play.Cancel(null);
        gate.Set();
        Wait(() => done == 1);
        Check(!Seen("\"ready\"") && Seen("\"closed\""), "prepare cancel");
        Begin();
        fault = "read";
        int callbacks = 0;
        Action<SampleRange,SampleResource> deny = (r,s) => { Check(r == null && s == null, "no bytes"); callbacks++; };
        play.Request(new string[0], deny);
        Wait(() => started.IsSet);
        play.Request(new[] { "bytes=5-9" }, deny);
        play.Cancel(null);
        Check(callbacks == 2, "synchronous revoke");
        gate.Set();
        Wait(() => done == 1);
        Check(reads == 1 && callbacks == 2 && failures == 0, "late response");
        var retained = new List<string>();
        foreach (string mode in new[] { "normal", "15999", "cancel", "page", "16000", "clock" })
            Transfer(mode, retained);
        Check(retained.Count == 0, "uncleared reply bytes " + String.Join(", ", retained));
        Console.WriteLine("revoke");
    }

    const BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;
    const int Block = 262144, Length = 2 * Block + 3;

    static byte[] Content(SampleResource stream)
    {
        return (byte[])typeof(SampleResource).GetField("content", Private).GetValue(stream);
    }

    static bool Matches(byte[] bytes)
    {
        if (bytes.Length != Length) return false;
        for (int i = 0; i < Length; i++)
            if (bytes[i] != 1 + i % 255) return false;
        return true;
    }

    void Transfer(string mode, List<string> retained)
    {
        bool success = mode == "normal" || mode == "15999", assembled = false;
        int clockFault = 0, first = 0, queued = 0;
        var blocks = new List<byte[]>();
        SampleResource body = null, tail = null, held = null;
        SampleRange full = null, part = null;
        byte[] raw = null;
        Begin(exchange: q => {
            var reply = Pipe(q);
            if (q.Command == "poll") return new SampleReply(q, Length, 300, 1, 60000, 660000, 60000);
            if (q.Command == "read")
            {
                // Every reply byte is nonzero, including the last byte of each block.
                for (int i = 0; i < reply.Data.Length; i++) reply.Data[i]++;
                blocks.Add(reply.Data);
                if (reads == 2)
                {
                    started.Set();
                    Check(gate.Wait(3500), "release second block");
                }
            }
            return reply;
        }, clock: () => {
            if (Thread.CurrentThread.ManagedThreadId != ui && Interlocked.Exchange(ref clockFault, 0) != 0)
                throw new IOException();
            return Clock();
        }, active: () => {
            if (mode != "page" || held != null) return true;
            var streams = (List<SampleResource>)typeof(SamplePlayback).GetField("streams", Private).GetValue(play);
            if (streams.Count == 0) return true;
            // Fail after assembly but before delivery. Retain the original array across revocation.
            held = streams[0];
            raw = Content(held);
            assembled = Matches(raw);
            throw new InvalidOperationException();
        });
        play.Request(new string[0], (r,s) => { first++; full = r; body = s; });
        Wait(() => started.IsSet);
        Check(blocks.Count == 2 && blocks[0].Length == Block && Array.TrueForAll(blocks[0], b => b == 0) &&
              blocks[1].Length == Block && Array.TrueForAll(blocks[1], b => b != 0), mode + " first cleared");
        play.Request(new[] { "bytes=1-1" }, (r,s) => { queued++; part = r; tail = s; });
        Check(first == 0 && queued == 0, mode + " pending");
        if (mode == "cancel")
        {
            play.Cancel(null);
            Check(first == 1 && queued == 1, "second block cancellation");
        }
        if (mode == "15999") Interlocked.Add(ref now, 15999);
        if (mode == "16000") Interlocked.Add(ref now, 16000);
        if (mode == "clock") Interlocked.Exchange(ref clockFault, 1);
        gate.Set();
        if (success)
        {
            Wait(() => queued != 0 || failures + done != 0);
            Check(first == 1 && queued == 1 && full.Status == 200 && part.Status == 206, mode + " replies");
            held = body;
            raw = Content(held);
            var copy = new byte[Length];
            assembled = Matches(raw) && body.Read(copy, 0, Length) == Length && Matches(copy);
            Check(tail.ReadByte() == 2 && tail.ReadByte() == -1, mode + " range");
            play.Cancel(null);
        }
        Wait(() => failures + done != 0);
        Check(first == 1 && queued == 1 && (success || (full == null && body == null && part == null && tail == null)),
              mode + " both completed once");
        Check(inCall == 0 && clockFault == 0 && play.Uri == null && done + failures == 1 &&
              done == (success || mode == "cancel" ? 1 : 0), mode + " terminal");
        Check(reads == blocks.Count && reads == (success ? 4 : mode == "page" ? 3 : 2), mode + " reads");
        if (success || mode == "page")
            Check(assembled && !held.CanRead && Array.TrueForAll(raw, b => b == 0), mode + " revoked body");
        int nonzero = 0;
        foreach (var data in blocks)
            foreach (byte value in data) if (value != 0) nonzero++;
        if (nonzero != 0) retained.Add(mode + "=" + nonzero);
    }

    void Limits()
    {
        Begin();
        Interlocked.Exchange(ref now, 30001);
        play.Tick();
        Wait(() => done == 1);
        Check(Seen("\"expired\"") && !Seen("\"closed\""), "idle");
        Begin();
        fault = "frame";
        play.Frame(SampleAction.Parse("library.frame:5:1:600000"));
        Wait(() => started.IsSet);
        play.Frame(SampleAction.Parse("library.frame:5:2:900000"));
        gate.Set();
        Wait(() => Seen("\"serial\":2"));
        Check(!Seen("\"serial\":1"), "discard stale frame");
        play.Cancel(null);
        Wait(() => done == 1);
        Begin();
        fault = "close";
        Interlocked.Exchange(ref now, 30001);
        play.Tick();
        Wait(() => started.IsSet);
        bool immediate = Seen("\"expired\"") && done == 0;
        gate.Set();
        Wait(() => done == 1);
        Check(immediate && !Seen("\"closed\""), "clear before a slow close");
        Begin();
        Interlocked.Exchange(ref now, 30000);
        advance = true;
        play.Frame(SampleAction.Parse("library.frame:5:1:1"));
        advance = false;
        Interlocked.Exchange(ref now, 60000);
        play.Tick();
        bool expired = Seen("\"expired\"");
        if (!expired) play.Cancel(null);
        Wait(() => done == 1);
        Check(expired, "single clock sample");
        Console.WriteLine("limits");
    }

    void Failures()
    {
        Begin("wrong");
        Wait(() => done == 1);
        Check(!Seen("\"ready\"") && Seen("\"failed\""), "wrong stream");
        Begin();
        fault = "stale";
        Interlocked.Exchange(ref now, 1002);
        Wait(() => done == 1);
        Check(Seen("\"stale\"") && failures == 0, "heartbeat");
        Begin();
        fault = "late";
        int denied = 0;
        play.Request(new string[0], (r,s) => { if (r == null && s == null) denied++; });
        Wait(() => done == 1);
        Check(denied == 1 && Seen("\"stale\"") && !Seen("\"closed\""), "stale block");
        Begin();
        throwOn = "complete";
        play.Cancel(null);
        Wait(() => failures + done != 0);
        Check(failures == 1 && done == 0, "completion exception");
        throwOn = null;
        Begin();
        throwOn = "closed";
        play.Cancel(null);
        Wait(() => failures + done != 0);
        Check(failures == 1 && done == 0, "termination notification");
        throwOn = null;
        Begin();
        throwOn = "failed";
        int rejected = 0;
        play.Request(new string[0], (range, body) => { if (range == null) rejected++; });
        play.Request(new string[0], (range, body) => { if (range == null) rejected++; });
        play.Cancel("stale");
        Wait(() => failures + done != 0);
        Check(failures == 1 && done == 0 && rejected == 2, "revoke after notification failure");
        Console.WriteLine("failures");
    }

    static int Main()
    {
        try
        {
            var suite = new PlaybackTests();
            SetSynchronizationContext(suite);
            suite.Commands();
            suite.Binding();
            suite.Playing();
            suite.Revoke();
            suite.Limits();
            suite.Failures();
            return 0;
        }
        catch (Exception e)
        {
            Console.Error.WriteLine(e.GetType().Name + " " + e.Message);
            return 1;
        }
    }
}
