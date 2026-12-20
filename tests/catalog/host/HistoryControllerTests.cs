using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;

// Use the real command parser, reader and controller. The pipe is scripted to
// exercise inconsistent snapshots and delays without a window or test media.
internal sealed class HistoryControllerTests : SynchronizationContext
{
    const string Origin = "https://studio.invalid/";
    const string Id = "0123456789abcdef0123456789abcdef";
    const string Clip = "{\"stream\":0,\"startTicks\":\"0\",\"stopTicks\":\"600000\",\"firstPts\":\"-9\",\"frames\":6}";
    static readonly string A = new string('a', 64), B = new string('b', 64);
    readonly BlockingCollection<Action> queue = new BlockingCollection<Action>();
    readonly ManualResetEventSlim gate = new ManualResetEventSlim(true);
    readonly List<string> messages = new List<string>();
    readonly ImportController host;
    readonly StatusReply status = new StatusReply { Ok = true, Revision = 100, ArchiveId = Id, RecordingCount = 2 };
    int calls, errors;
    bool active = true, supported = true, blank, shifted, changed, truncated, expanded;
    string hint, requested;
    int start;

    static void Check(bool condition)
    {
        if (!condition) throw new Exception("unexpected history result");
    }

    static void Commands()
    {
        foreach (string action in new[] { "library.history:2:1:0", "library.versions:2147483647:2147483646:19",
            "library.older:10:8", "library.newer:3:2", "library.all:9:1" })
        {
            Check(DesktopProtocol.Accepts(Origin, Origin, action));
            Check(!DesktopProtocol.Accepts(Origin, Origin + "#", action));
            Check(!DesktopProtocol.Accepts("", Origin, action));
            Check(DesktopProtocol.AllowedDuringRequest(action, false));
            Check(DesktopProtocol.AllowedDuringRequest(action, true));
            Check(!DesktopProtocol.Accepts(Origin, Origin, action + ":0"));
        }
        foreach (string action in new[] { "library.history:1:1:0", "library.history:2:0:0",
            "library.history:3:4:0", "library.history:2:1:20", "library.history:2:1:+0",
            "library.history:2:1:-0", "library.history:2:1:00", "library.history:2:1:0\0",
            "library.history:2:1:0\n", "library.versions:1:2:0", "library.versions:2:1",
            "library.older:02:1", "library.newer:2147483648:1", "library.all:9:09",
            "quality.history:2:1:0", "library.history:2:1:" + A, "library.save:4:3:1" })
            Check(!DesktopProtocol.Accepts(Origin, Origin, action));
        Console.WriteLine("commands");
    }

    HistoryControllerTests(bool readOnly = false)
    {
        SetSynchronizationContext(this);
        status.ReadOnly = readOnly;
        host = new ImportController(List, () => { throw new Exception(); }, () => active, messages.Add,
            waiting => { }, () => errors++, Read);
        host.Open(status);
        Pump(() => !host.Busy);
        Act("library.find:1:0:::", "found");
    }

    public override void Post(SendOrPostCallback callback, object data)
    {
        queue.Add(() => callback(data));
    }

    void Pump(Func<bool> done)
    {
        var clock = Stopwatch.StartNew();
        while (!done())
        {
            Action callback;
            if (clock.ElapsedMilliseconds > 21000 || !queue.TryTake(out callback, 20000))
                throw new TimeoutException();
            callback();
        }
    }

    void Act(string message, string expected)
    {
        int before = messages.Count;
        host.Handle(message);
        Pump(() => !host.Busy);
        Check(errors == 0 && messages.Count == before + (expected == null ? 0 : 1));
        if (expected == null) return;
        string last = messages[before];
        if (!last.Contains("\"seq\":" + message.Split(':')[1] + ",") || !last.Contains(expected))
        {
            Console.WriteLine("request=" + message + " expected=" + expected + " found=" +
                last.Contains("\"state\":\"found\"") + " total21=" + last.Contains("\"total\":21,"));
            throw new Exception("reply mismatch");
        }
        if (!message.StartsWith("library.find", StringComparison.Ordinal))
            Check(last.Contains("\"type\":\"history\"") && !last.Contains("同名"));
    }

    LibraryReply List(string op, string id, StatusReply snapshot, string body)
    {
        Check(op == "query" || op == "find");
        var reply = new LibraryReply { Revision = snapshot.Revision, Count = 2, Matched = 2 };
        foreach (string fp in new[] { A, B })
            reply.Rows.Add(new LibraryRow { Fingerprint = fp, Mode = "reference", Name = "同名.mp4",
                Size = 100, Labels = new CatalogLabels { Session = "", Opponent = "", Goal = "" } });
        return reply;
    }

    static string Row(int version, int previous, bool alternate)
    {
        string value = (version % 2 == 0) != alternate ? "adjust" : "good";
        return "{\"clip\":" + Clip + ",\"version\":" + version + ",\"previous\":" + previous +
            ",\"answers\":{\"court\":\"" + value + "\",\"feet\":\"unknown\",\"far\":\"unknown\",\"shake\":\"unknown\"}" +
            ",\"origins\":{\"court\":" + version + ",\"feet\":0,\"far\":0,\"shake\":0}" +
            ",\"observed\":false,\"restore\":0,\"cameraVersion\":null,\"courtVersion\":null}";
    }

    HistoryPage Read(StatusReply snapshot, string fp, HistoryClip clip, int offset)
    {
        Interlocked.Increment(ref calls);
        gate.Wait();
        string query = Encoding.ASCII.GetString(DesktopProtocol.HistoryRequest(Id, snapshot, fp, clip, offset));
        Check(query.Contains("\"op\":\"quality.history\"") && query.Contains("\"fingerprint\":\"" + fp + "\""));
        requested = fp + (clip == null ? "" : clip.Json());
        start = offset;
        string wire;
        if (hint != null)
            wire = "{\"ok\":false,\"id\":\"" + Id + "\",\"error\":\"STALE\",\"retry\":true,\"hint\":\"stale\"}";
        else
        {
            int total = blank || !supported ? 0 : truncated ? 21 : expanded ? 63 : 23;
            var rows = new List<string>();
            for (int j = offset; j < Math.Min(total, offset + 20); ++j)
            {
                int top = expanded ? (clip == null ? 70 : 90) : 50;
                int version = top - j - (shifted ? 2 : 0);
                int previous = j + 1 == total ? 0 : version - 1;
                if (expanded && clip != null && j == 19) previous = 50;
                rows.Add(Row(version, previous, changed));
            }
            wire = "{\"ok\":true,\"id\":\"" + Id + "\",\"rev\":100,\"result\":{\"fingerprint\":\"" +
                fp + "\",\"supported\":" + (supported ? "true" : "false") + ",\"total\":" + total +
                ",\"offset\":" + offset + ",\"rows\":[" + String.Join(",", rows) + "]}}";
        }
        return DesktopProtocol.ReadHistory(new MemoryStream(Encoding.ASCII.GetBytes(wire + "\n")),
            Id, snapshot, fp, clip, offset);
    }

    static void Binding()
    {
        var t = new HistoryControllerTests(true);
        t.Act("library.history:2:1:2", "stale");
        t.Act("library.history:3:2:0", "stale");
        Check(t.calls == 0);
        t.Act("library.history:4:1:0", A);
        Check(t.requested == A);
        t.Act("library.history:4:1:1", null);
        t.Act("library.history:5:1:1", B);
        Check(t.requested == B);
        t.Act("library.versions:6:4:0", "stale");
        t.Act("library.find:7:0:::", "found");
        t.Act("library.history:8:1:0", "stale");
        t.Act("library.older:9:5", "stale");
        t.Act("library.history:10:7:0", A);
        t.status.Revision++;
        t.Act("library.versions:11:10:0", "stale");
        Check(t.calls == 3);
        Console.WriteLine("binding");
    }

    static void Paging()
    {
        var t = new HistoryControllerTests();
        t.Act("library.history:2:1:0", "\"clip\":null");
        t.Act("library.older:3:2", "\"offset\":20");
        Check(t.start == 20 && t.requested == A);
        t.Act("library.versions:4:3:2", "\"offset\":0");
        Check(t.requested.StartsWith(A + "{") && t.requested.Contains("\"firstPts\":\"-9\""));
        t.Act("library.older:5:4", "\"offset\":20");
        t.Act("library.newer:6:5", "\"offset\":0");
        t.Act("library.all:7:6", "\"offset\":20");
        Check(t.requested == A && t.start == 20);
        t.Act("library.newer:8:7", "\"offset\":0");
        t.Act("library.newer:9:8", "stale");
        t.Act("library.history:10:1:0", "found");
        t.Act("library.all:11:10", "stale");
        t.Act("library.history:12:1:0", "found");
        t.Act("library.older:13:12", "\"offset\":20");
        t.Act("library.versions:14:13:3", "stale");
        Check(t.calls == 10);
        Console.WriteLine("paging");
    }

    static void Inconsistent()
    {
        var t = new HistoryControllerTests();
        t.Act("library.history:2:1:0", "found");
        t.shifted = true;
        t.Act("library.older:3:2", "invalid");
        t.shifted = false;
        t.Act("library.history:4:1:0", "found");
        t.changed = true;
        t.Act("library.versions:5:4:0", "invalid");
        t.changed = false;
        t.Act("library.history:6:1:0", "found");
        t.Act("library.versions:7:6:1", "found");
        t.changed = true;
        t.Act("library.all:8:7", "invalid");
        t.Act("library.history:9:1:0", "found");
        t.blank = true;
        t.Act("library.versions:10:9:1", "invalid");
        t.Act("library.older:11:9", "stale");
        // All three visible items on the second recording page belong to
        // this clip. Twenty newer results cannot leave room for only one.
        t.blank = false;
        t.Act("library.history:12:1:0", "found");
        t.Act("library.older:13:12", "found");
        t.truncated = true;
        t.Act("library.versions:14:13:2", "invalid");
        // The full view has only 20 slots above the middle page. The
        // filtered second page cannot add 20 more above it.
        t.truncated = false;
        t.expanded = true;
        t.Act("library.history:15:1:0", "found");
        t.Act("library.older:16:15", "found");
        t.Act("library.versions:17:16:0", "found");
        t.Act("library.older:18:17", "invalid");
        Console.WriteLine("inconsistent");
    }

    static void Empty()
    {
        var t = new HistoryControllerTests();
        t.blank = true;
        t.Act("library.history:2:1:1", "\"supported\":true");
        t.Act("library.older:3:2", "stale");
        t.supported = false;
        t.Act("library.history:4:1:1", "\"supported\":false");
        t.Act("library.versions:5:4:0", "stale");
        t.hint = "stale";
        t.Act("library.history:6:1:1", "stale");
        t.Act("library.history:7:1:1", "stale");
        Check(t.calls == 3);
        Console.WriteLine("empty");
    }

    static void Defer()
    {
        var t = new HistoryControllerTests();
        string waiting = null;
        Check(!t.host.DeferDuringPlayback("library.history:3:2:0", ref waiting));
        Check(!t.host.DeferDuringPlayback("library.versions:3:1:0", ref waiting));
        Check(t.host.DeferDuringPlayback("library.history:4:1:1", ref waiting));
        Check(!t.host.DeferDuringPlayback("library.history:5:1:0", ref waiting));
        Check(t.calls == 0 && waiting == "library.history:4:1:1");
        t.Act(waiting, B);
        Check(t.calls == 1);
        Console.WriteLine("defer");
    }

    static HistoryControllerTests Hold()
    {
        var t = new HistoryControllerTests();
        t.gate.Reset();
        t.host.Handle("library.history:2:1:1");
        Check(t.host.Busy && t.host.Listing);
        Check(SpinWait.SpinUntil(() => Volatile.Read(ref t.calls) == 1, 3000));
        return t;
    }

    static void Drain(bool timeout)
    {
        var t = Hold();
        int n = t.messages.Count;
        t.host.Handle("library.history:3:1:0");
        Check(t.messages.Count == n + 1 && t.messages[n].Contains("busy"));
        t.gate.Set();
        t.Pump(() => !t.host.Busy);
        Check(t.messages.Count == n + 1 && t.calls == 1 && !t.host.Listing);
        t.Act("library.history:4:1:0", A);
        t = Hold();
        n = t.messages.Count;
        t.host.DismissHistory();
        t.gate.Set();
        t.Pump(() => !t.host.Busy);
        Check(t.messages.Count == n && t.errors == 0);
        t = Hold();
        n = t.messages.Count;
        t.active = false;
        t.gate.Set();
        t.Pump(() => !t.host.Busy);
        Check(t.messages.Count == n && t.errors == 0);
        Console.WriteLine("drain");
        if (!timeout) return;
        t = Hold();
        n = t.messages.Count;
        t.Pump(() => t.messages.Count > n);
        Check(t.messages[n].Contains("timeout") && t.host.Busy);
        t.gate.Set();
        t.Pump(() => !t.host.Busy);
        Check(t.messages.Count == n + 1 && t.calls == 1 && !t.host.Listing);
        t.Act("library.versions:3:2:0", "stale");
        t.Act("library.history:4:1:0", A);
        Console.WriteLine("timeout");
    }

    static int Main(string[] args)
    {
        try { Run(args); return 0; }
        catch (Exception problem) { Console.Error.WriteLine(problem.GetType().Name); return 1; }
    }

    static void Run(string[] args)
    {
        Commands();
        Binding();
        Paging();
        Inconsistent();
        Empty();
        Defer();
        Drain(args.Length == 1 && args[0] == "--timeout");
    }
}
