using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;

// Synthetic pipe replies and a UI queue. All parsing, requests, decisions and
// outgoing page messages use the actual host. No file selector or media I/O.
internal sealed class InspectionTests : SynchronizationContext
{
    const string Origin = "https://studio.invalid/";
    const string Waiting = "{\"state\":\"running\",\"phase\":\"waiting\",\"done\":0,\"total\":0}";
    const string Hash = "{\"state\":\"running\",\"phase\":\"hash\",\"done\":12,\"total\":77}";
    const string Cancelled = "{\"state\":\"cancelled\"}";
    const string Detail = ",\"codec\":\"hevc\",\"width\":3840,\"height\":2160,\"rotation\":\"90\"," +
                          "\"frames\":239,\"stream\":1,\"durationMs\":9999";
    static readonly string Id = new string('f', 32);
    static readonly string A = new string('a', 64), B = new string('b', 64);
    static readonly string Probe = Waiting.Replace("waiting", "probe");
    static int checks;

    static void Check(bool ok)
    {
        if (!ok) throw new Exception("check " + (checks + 1));
        Interlocked.Increment(ref checks);
    }

    static void Reject(Action action)
    {
        try { action(); }
        catch (InvalidDataException) { Check(true); return; }
        throw new Exception("accepted " + (checks + 1));
    }

    static string Target(string fp)
    {
        return "{\"fingerprint\":\"" + fp + "\"}";
    }

    static string Completed(string fp, string state = "inspected")
    {
        return "{\"state\":\"" + state + "\",\"fingerprint\":\"" + fp + "\",\"recordings\":2," +
            "\"mode\":\"" + (fp == A ? "reference" : "managed") + "\"" +
            (state == "inspected" ? Detail : "") + "}";
    }

    static LibraryReply Read(string op, string result, long revision = 8, string id = null)
    {
        string data = result.StartsWith("!", StringComparison.Ordinal) ?
            "\"ok\":false,\"error\":\"UNAVAILABLE\",\"retry\":true,\"hint\":\"" + result.Substring(1) + "\"" :
            "\"ok\":true,\"rev\":" + revision + ",\"result\":" + result;
        string wire = "{\"id\":\"" + (id ?? Id) + "\"," + data + "}\n";
        return DesktopProtocol.ReadLibrary(new MemoryStream(Encoding.ASCII.GetBytes(wire)), id ?? Id, op);
    }

    static void Commands()
    {
        const string op = "library.inspect";
        foreach (string tail in new[] { "", ":2:1", ":2:1:0:1", ":1:1:0", ":2:0:0", ":3:4:1",
            ":2:1:-1", ":2:1:20", ":2:1:00", ":02:1:0", ":2:01:0", ":2:1:0\n", ":2:1:\u0661",
            ":2:1:+0", ":2147483648:1:0", ":2:1:0:" + A, @":2:1:0:D:\x.mp4", ":2:1:0\0" })
            Check(!DesktopProtocol.LibraryAction(op + tail));
        foreach (string input in new[] { op + ":2:1:0", op + ":2147483647:2147483646:19" })
        {
            Check(DesktopProtocol.Accepts(Origin, Origin, input));
            Check(!DesktopProtocol.Accepts("file:///test", Origin, input));
            Check(!DesktopProtocol.Accepts(Origin, "about:blank", input));
            Check(DesktopProtocol.AllowedDuringRequest(input, true));
        }
        var status = new StatusReply { Ok=true, ArchiveId=Id, Revision=8 };
        foreach (string body in new[] { "{}", Target(Id), Target(A.ToUpperInvariant()), Target(A).Replace("}", ",\"stream\":1}"),
            Target(A).Replace("fingerprint", "path"), Target(A).Replace("}", ",\"fingerprint\":\"" + A + "\"}") })
            Reject(() => DesktopProtocol.LibraryRequest("inspect", Id, status, body));
        Console.WriteLine("commands");
    }

    static void Replies()
    {
        foreach (string allowed in new[] { Waiting, Hash, Probe })
            Check(Read("inspect", allowed).State == "running");
        foreach (string failure in new[] { "origin", "format", "archive", "timeout" })
            Check(Read("inspect", "!" + failure).Hint == failure);
        foreach (string wrong in new[] { "copy", "commit", "retry", "verify" })
            Reject(() => Read("inspect", Waiting.Replace("waiting", wrong)));
        foreach (string wrong in new[] { Hash.Replace("12", "78"), Hash.Replace("12", "false"),
            Hash.Replace("12", "0").Replace("77", "0"), Waiting.Replace("total\":0", "total\":1"),
            Probe.Replace(":0", ":1"), Cancelled, Completed(A, "verified"), Completed(A, "relinked") })
            Reject(() => Read("inspect", wrong));
        Reject(() => Read("inspect", Waiting, 1000000000000L));
        string good = Completed(A);
        foreach (string op in new[] { "inspect", "query", "find", "prepare", "locate", "annotate", "relink", "verify", "import" })
            Reject(() => Read(op, good));
        foreach (string op in new[] { "progress", "cancel" })
        {
            foreach (string fp in new[] { A, B })
                foreach (string rotation in new[] { "0", "90", "180", "270", "unknown" })
                    Check(Read(op, Completed(fp).Replace("\"90\"", "\"" + rotation + "\"")).State == "inspected");
            Check(Read(op, good.Replace("hevc", "h264").Replace("3840", "8192").Replace("2160", "4320")
                .Replace("239", "20000000").Replace("stream\":1", "stream\":31").Replace("9999", "9007199254740991"),
                999999999999L).State == "inspected");
            Check(Read(op, good.Replace("3840", "1").Replace("2160", "1").Replace("239", "1")
                .Replace("stream\":1", "stream\":0").Replace("9999", "0")).State == "inspected");
            Reject(() => Read(op, good, 1000000000000L));
            foreach (string field in good.Substring(1, good.Length - 2).Split(','))
            {
                string without = good.Replace("," + field, "").Replace(field + ",", "");
                Reject(() => Read(op, without));
                Reject(() => Read(op, good.Replace("}", "," + field + "}")));
                foreach (string invalid in new[] { "false", "true", "null", "1.0", "{}", "[]" })
                    Reject(() => Read(op, good.Replace(field, field.Split(':')[0] + ":" + invalid)));
            }
            foreach (string bad in new[] { good.Replace("hevc", "H264"), good.Replace("hevc", "av1"),
                good.Replace("3840", "0"), good.Replace("2160", "0"), good.Replace("3840", "8193"),
                good.Replace("2160", "8193"), good.Replace("3840", "8192").Replace("2160", "4321"),
                good.Replace("\"90\"", "90"), good.Replace("90", "-90"), good.Replace("90", "360"),
                good.Replace("239", "0"), good.Replace("239", "20000001"), good.Replace("239", "\"239\""),
                good.Replace("stream\":1", "stream\":-1"), good.Replace("stream\":1", "stream\":32"),
                good.Replace("9999", "-1"), good.Replace("9999", "9007199254740992"), good.Replace("9999", "01"),
                good.Replace("9999", "1e2"), good.Replace("recordings\":2", "recordings\":0"),
                good.Replace(A, Id), good.Replace(A, A.ToUpperInvariant()), good.Replace("reference", "copy"),
                good.Replace("}", ",\"path\":\"private\"}"), good.Replace("}", ",\"done\":0}"),
                good.Replace("}", ",\"name\":\"eA==\"}"), good.Replace("inspected", "verified"),
                good.Replace("inspected", "relinked"), good.Replace("inspected", "added"),
                good.Replace("inspected", "duplicate"), good.Replace("inspected", "cancelled") })
                Reject(() => Read(op, bad));
        }
        Console.WriteLine("closed reply schema");
    }

    readonly BlockingCollection<Action> queue = new BlockingCollection<Action>();
    readonly Queue<Func<string,string,string,LibraryReply>> script =
        new Queue<Func<string,string,string,LibraryReply>>();
    readonly HashSet<string> ids = new HashSet<string>();
    readonly List<string> notes = new List<string>();
    readonly ManualResetEventSlim gate = new ManualResetEventSlim(true);
    readonly StatusReply archive = new StatusReply { Ok=true, ArchiveId=Id, RecordingCount=2, Revision=8 };
    readonly ImportController host;
    int errors, picks;
    bool active = true, deadline, unexpected;
    string job;
    string Last { get { return notes[notes.Count - 1]; } }

    InspectionTests(bool readOnly = false)
    {
        SetSynchronizationContext(this);
        archive.ReadOnly = readOnly;
        host = new ImportController(Exchange, () => { picks++; return @"D:\clip.mp4"; }, () => active,
            notes.Add, waiting => { Check(deadline != waiting); deadline = waiting; }, () => errors++);
        Open();
    }

    public override void Post(SendOrPostCallback callback, object state)
    {
        queue.Add(() => callback(state));
    }

    void Pump(Func<bool> until)
    {
        var clock = Stopwatch.StartNew();
        while (!until())
        {
            Action next;
            if (clock.ElapsedMilliseconds > 5000 || !queue.TryTake(out next, 4900))
                throw new TimeoutException("timeout at check " + checks);
            next();
        }
    }

    void Drain(int expectedErrors = 0)
    {
        Pump(() => !host.Busy);
        Check(!deadline && !host.SourceRunning && !unexpected && script.Count == 0);
        Check(errors == expectedErrors && archive.RecordingCount == 2 && archive.Revision == 8);
    }

    LibraryReply Exchange(string op, string id, StatusReply state, string body)
    {
        unexpected = true;
        if (!gate.Wait(4000)) throw new TimeoutException();
        Check(ids.Add(id) && Object.ReferenceEquals(archive, state) && state.Revision == 8);
        string wire = Encoding.ASCII.GetString(DesktopProtocol.LibraryRequest(op, id, state, body));
        string actualOp = op == "find" ? "query" : op;
        Check(wire == "{\"v\":1,\"op\":\"library." + actualOp + "\",\"id\":\"" + id +
            "\",\"archive\":\"" + Id + "\",\"rev\":8,\"body\":" + body + "}\n");
        var reply = script.Dequeue()(op, id, body);
        unexpected = false;
        return reply;
    }

    void Expect(string operation, string result, string expectedBody = null, long rev = 8)
    {
        script.Enqueue((op, id, body) =>
        {
            Check(op == operation && deadline == (op != "query" && op != "find"));
            if (op == "progress" || op == "cancel")
                Check(job != null && body == "{\"operation\":\"" + job + "\"}");
            else
            {
                Check(body == expectedBody);
                job = id;
            }
            return Read(op, result, rev, id);
        });
    }

    const string Empty = "{\"session\":\"\",\"opponent\":\"\",\"goal\":\"\"}";

    static string Table(bool find)
    {
        string labels = find ? ",\"version\":0,\"prior\":null,\"labels\":" + Empty : "";
        string row = "{\"name\":\"Y2xpcC5tcDQ=\",\"mode\":\"reference\",\"size\":77,\"fingerprint\":\"" + A + "\"" + labels + "}";
        return "{\"recordings\":2,\"offset\":0," + (find ? "\"matched\":2," : "") + "\"rows\":[" + row + "," +
            row.Replace(A, B).Replace("reference", "managed") + "]}";
    }

    void Open()
    {
        Expect("query", Table(false), "{\"offset\":0}");
        host.Open(archive);
        Drain();
        Check(Last.Contains("\"type\":\"library\""));
    }

    void Find(int sequence = 1)
    {
        Expect("find", Table(true), "{\"offset\":0,\"filters\":" + Empty + "}");
        host.Handle("library.find:" + sequence + ":0:::");
        Drain();
        Check(Last.Contains("\"state\":\"found\""));
    }

    static string Notice(int seq, string result)
    {
        return "{\"type\":\"source\",\"seq\":" + seq + "," + result.Substring(1);
    }

    void Refused(string action, int seq, string hint)
    {
        int count = notes.Count;
        host.Handle("library." + action);
        Check(notes.Count == count + 1 && Last == Notice(seq, "{\"state\":\"failed\",\"hint\":\"" + hint + "\"}"));
    }

    void Success(int seq, int page, string fp)
    {
        int count = notes.Count;
        Expect("inspect", Waiting, Target(fp));
        Expect("progress", Hash);
        Expect("progress", Probe);
        Expect("progress", Completed(fp));
        host.Handle("library.inspect:" + seq + ":" + page + (fp == A ? ":0" : ":1"));
        Drain();
        Check(notes.Count == count + 4 && notes[count] == Notice(seq, Waiting) &&
              notes[count+1] == Notice(seq, Hash) && notes[count+2] == Notice(seq, Probe));
        Check(Last == Notice(seq, Completed(fp).Replace("\"recordings\":", "\"rev\":8,\"recordings\":")));
        Check(picks == 0);
    }

    void Lifecycle()
    {
        Refused("inspect:2:1:0", 2, "stale");
        Find(3);
        Refused("inspect:4:3:2", 4, "stale");
        Find(5);
        Refused("inspect:6:3:0", 6, "stale");
        Success(7, 5, A);
        int count = notes.Count;
        host.Handle("library.inspect:7:5:1");
        Check(count == notes.Count && !host.Busy);
        Refused("relink:8:7", 8, "stale");
        Success(9, 5, B);
        Expect("inspect", Waiting, Target(A));
        Expect("progress", "!origin");
        host.Handle("library.inspect:10:5:0");
        Drain();
        Check(Last == Notice(10, "{\"state\":\"failed\",\"hint\":\"origin\"}"));
        Expect("inspect", Waiting, Target(B));
        Expect("progress", "!format");
        host.Handle("library.inspect:11:5:1");
        Drain();
        Check(Last == Notice(11, "{\"state\":\"failed\",\"hint\":\"format\"}"));
        Success(12, 5, B);
        Expect("inspect", "!stale", Target(A));
        host.Handle("library.inspect:13:5:0");
        Drain();
        Check(Last == Notice(13, "{\"state\":\"failed\",\"hint\":\"stale\"}"));
        Refused("inspect:14:5:1", 14, "stale");
        Find(15);
        Open();
        Refused("inspect:16:15:1", 16, "stale");
        Console.WriteLine(archive.ReadOnly ? "reader" : "writer");
    }

    void Overlap(bool late)
    {
        Find();
        Expect("inspect", Waiting, Target(A));
        Expect("cancel", late ? Completed(A) : Probe);
        if (!late) Expect("progress", Cancelled);
        gate.Reset();
        host.Handle("library.inspect:2:1:0");
        Check(deadline && host.SourceRunning);
        Refused("inspect:3:1:1", 3, "busy");
        Refused("verify:4:1:0", 4, "busy");
        Refused("locate:5:1:0", 5, "busy");
        Refused("relink:6:5", 6, "busy");
        host.Handle("library.find:7:0:::");
        Check(Last.Contains("\"hint\":\"busy\"") && Last.Contains("\"type\":\"catalog\""));
        host.Handle("library.pick");
        Check(Last.Contains("\"hint\":\"busy\"") && Last.Contains("\"type\":\"import\""));
        host.Handle("library.cancel");
        host.Handle("library.stop:2");
        gate.Set();
        Pump(() => Last == Notice(2, Waiting));
        host.Handle("library.stop:2");
        Drain();
        Check(Last == Notice(2, Cancelled) && !notes.Exists(note => note.Contains("inspected")));
        Success(8, 1, B);
        Console.WriteLine(late ? "late success discarded" : "cancel and retry");
    }

    void Selection(bool locate)
    {
        Find();
        string selection = "{\"name\":\"Y2xpcC5tcDQ=\",\"size\":77,\"free\":200,\"copyBytes\":0}";
        Expect(locate ? "locate" : "prepare", selection, DesktopProtocol.SelectionBody(@"D:\clip.mp4", locate ? A : null));
        Expect("cancel", Cancelled);
        gate.Reset();
        host.Handle(locate ? "library.locate:2:1:0" : "library.pick");
        Refused("inspect:3:1:0", 3, "busy");
        Pump(() => deadline);
        const string early = "library.inspect:4:1:0";
        if (DesktopProtocol.AllowedDuringRequest(early, host.SourceRunning)) host.Handle(early);
        gate.Set();
        if (Last != Notice(4, "{\"state\":\"failed\",\"hint\":\"busy\"}"))
            throw new Exception("no busy reply during " + (locate ? "locate" : "prepare"));
        Pump(() => Last.Contains("\"state\":\"selected\""));
        Refused("inspect:5:1:0", 5, "busy");
        host.Handle(locate ? "library.stop:2" : "library.cancel");
        Drain();
        Check(picks == 1 && Last.Contains("\"state\":\"cancelled\""));
    }

    void PollFault(string result, long rev = 8, string op = "inspect")
    {
        Find();
        Expect(op, Waiting, Target(A));
        Expect("progress", result, null, rev);
        int count = notes.Count;
        host.Handle("library." + op + ":2:1:0");
        Drain(1);
        Check(notes.Count == count + 1 && Last == Notice(2, Waiting));
    }

    void ManagedOrigin()
    {
        Find();
        Expect("inspect", Waiting, Target(B));
        Expect("progress", "!origin");
        host.Handle("library.inspect:2:1:1");
        Drain(1);
        Check(Last == Notice(2, Waiting));
    }

    void Closed()
    {
        Find();
        int count = notes.Count;
        Expect("inspect", Waiting, Target(A));
        gate.Reset();
        host.Handle("library.inspect:2:1:0");
        active = false;
        gate.Set();
        Drain();
        Check(notes.Count == count);
    }

    static int Main()
    {
        try
        {
            Commands();
            Replies();
            foreach (bool flag in new[] { false, true })
            {
                new InspectionTests(flag).Lifecycle();
                new InspectionTests().Overlap(flag);
                new InspectionTests().Selection(flag);
            }
            foreach (string bad in new[] { Completed(A, "verified"), Completed(A, "relinked"), Completed(A, "duplicate"),
                Completed(A, "added"), Completed(A).Replace(A, B), Completed(A).Replace("reference", "managed"),
                Completed(A).Replace("recordings\":2", "recordings\":3"), Hash.Replace("77", "78"),
                Probe.Replace("probe", "commit"), Waiting.Replace("waiting", "copy"), Probe.Replace(":0", ":1") })
                new InspectionTests().PollFault(bad);
            foreach (string bad in new[] { Completed(A), Cancelled, Hash })
                new InspectionTests().PollFault(bad, 9);
            new InspectionTests().PollFault(Completed(A), 8, "verify");
            new InspectionTests().ManagedOrigin();
            new InspectionTests().Closed();
            Console.WriteLine("disjoint selections, invalid polls, inactive window");
            Console.WriteLine("checks=" + checks);
            return 0;
        }
        catch (Exception error)
        {
            Console.WriteLine(error);
            return 1;
        }
    }
}
