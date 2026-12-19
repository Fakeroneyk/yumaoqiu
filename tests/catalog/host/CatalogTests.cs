using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;

// Real DesktopProtocol and ImportController on a single dispatch thread.
// The scripted exchange never opens an archive, a window or any recording.
internal sealed class CatalogTests : SynchronizationContext
{
    const string Origin = "https://studio.invalid/";
    const string Empty = "{\"session\":\"\",\"opponent\":\"\",\"goal\":\"\"}";
    const string Input = "周六 \"<球>🏸";
    static readonly string A = new string('a', 64), B = new string('b', 64);
    static readonly string Id = new string('c', 32);
    static int checks;
    static string B64(string value) { return Convert.ToBase64String(Encoding.UTF8.GetBytes(value)); }
    static string Fields(string text) { return Empty.Replace("session\":\"\"", "session\":\"" + B64(text) + "\""); }
    static string Find(int index) { return "library.find:" + index + ":0:::"; }
    static string Save(int index, int find, int row, int version)
    {
        return "library.annotate:" + index + ":" + find + ":" + row + ":" + version + ":" + B64(Input) + "::";
    }

    static void Check(bool ok)
    {
        if (!ok) throw new Exception("check " + (checks + 1));
        checks++;
    }

    static void Reject(Action action)
    {
        try { action(); }
        catch (InvalidDataException) { checks++; return; }
        throw new Exception("accepted " + (checks + 1));
    }

    static string Row(string fp, bool catalog)
    {
        string row = "{\"name\":\"" + B64("比赛.mp4") + "\",\"size\":888,\"mode\":\"reference\",\"fingerprint\":\"" + fp + "\"";
        if (catalog)
        {
            row += fp == A ? ",\"version\":0,\"labels\":" + Empty + ",\"prior\":null"
                           : ",\"version\":7,\"labels\":" + Fields(Input) + ",\"prior\":" + Empty;
        }
        return row + "}";
    }

    static string Found(bool catalog)
    {
        return "{\"offset\":0,\"recordings\":2," + (catalog ? "\"matched\":2," : "") +
            "\"rows\":[" + Row(A, catalog) + "," + Row(B, catalog) + "]}";
    }

    static LibraryReply Read(string op, string result, long revision = 8)
    {
        string wire = "{\"ok\":true,\"id\":\"" + Id + "\",\"result\":" + result + ",\"rev\":" + revision + "}\n";
        return DesktopProtocol.ReadLibrary(new MemoryStream(Encoding.ASCII.GetBytes(wire)), Id, op);
    }

    static LibraryReply Failure(string op, string code, string retry, string hint)
    {
        string wire = "{\"ok\":false,\"id\":\"" + Id + "\",\"error\":\"" + code +
            "\",\"retry\":" + retry + ",\"hint\":\"" + hint + "\"}\n";
        return DesktopProtocol.ReadLibrary(new MemoryStream(Encoding.ASCII.GetBytes(wire)), Id, op);
    }

    static void ValidActions()
    {
        string longText = String.Concat(System.Linq.Enumerable.Repeat("🏸", 80));
        string b64 = B64(longText);
        foreach (string s in new[] { Find(1), Save(2,1,0,0), "library.find:2147483647:2147483640:::",
            "library.annotate:2147483647:2147483646:19:999999999999:" + b64 + ":" + b64 + ":" + b64 })
        {
            Check(DesktopProtocol.Accepts(Origin, Origin, s));
            Check(!DesktopProtocol.Accepts("file:///x", Origin, s));
            Check(!DesktopProtocol.Accepts(Origin, Origin + "#x", s));
        }
        foreach (string s in new[] { null, "", Find(1) + ":", "library.find:1:0::", "library.find:0:0:::",
            "library.find:01:0:::", "library.find:1:-20:::", "library.find:1:020:::", "library.find:1:21:::",
            "library.find:+1:0:::", "library.find:2147483648:0:::", "library.find:1:2147483660:::",
            "library.find:1:0:" + Id + ":::", Save(2,1,0,0) + ":", Save(2,1,20,0), Save(2,1,-1,0),
            Save(2,0,0,0), Save(2,2,0,0), Save(2,3,0,0), Save(2,1,0,-1), "library.annotate:2:1:0:00:::",
            "library.annotate:2:1:0:9007199254740992:::", "library.annotate:2:0:0:::",
            "library.annotate:2:1:0:1000000000000:::", "library.find:1:0:::x" + new string('x',1500) })
            Check(!DesktopProtocol.Accepts(Origin, Origin, s));
        foreach (var bad in new[] {"YR==", " YQ==", "YQ==\n", "/w==", "7aCA", "a@", B64(longText + "x"),
            B64(new string(' ',81)), B64("\u0085"), B64("a\u202eb"), B64("a\u2069"), B64("\u061c"),
            B64("\u2028"), B64("x\n"), B64("\tx"), B64("\0x")})
        {
            Check(!DesktopProtocol.Accepts(Origin, Origin, Find(2) + bad));
            Check(!DesktopProtocol.Accepts(Origin, Origin, Save(2,1,0,0) + bad));
        }
        var labels = DesktopProtocol.CatalogAction("library.find:123:40:" + B64("\u2003P  Q\u00a0") +
            ":" + B64("李/周") + ":" + B64("接杀"));
        Check(labels.Offset == 40 && labels.Labels.Session == "P  Q" && labels.Labels.Opponent == "李/周" &&
              labels.Labels.Goal == "接杀");
        Check(labels.Labels.Json(true) == "{\"session\":\"" + B64("P  Q") + "\",\"opponent\":\"" +
            B64("李/周") + "\",\"goal\":\"" + B64("接杀") + "\"}");
        foreach (string edge in new[] {"\u180e", "\ufeff", "\u200b"})
            Check(DesktopProtocol.CatalogAction(Find(1) + B64(edge)).Labels.Goal == edge);
        Console.WriteLine("commands");
    }

    static void Replies()
    {
        var found = Found(true);
        Check(Read("find", found).Rows.Count == 2);
        Check(Read("query", Found(false)).Rows.Count == 2);
        Check(Read("find", "{\"offset\":40,\"recordings\":43,\"matched\":21,\"rows\":[]}").Rows.Count == 0);
        Reject(() => Read("query", found));
        Reject(() => Read("find", Found(false)));
        foreach (var bad in new[] {
            found.Replace("\"matched\":2", "\"matched\":3"),
            found.Replace("\"matched\":2", "\"matched\":1"),
            found.Replace("\"matched\":2", "\"matched\":2,\"matched\":2"),
            found.Replace("\"offset\":0", "\"offset\":1"),
            found.Replace("\"size\":888", "\"size\":true"),
            found.Replace("\"version\":7", "\"version\":9"),
            found.Replace("\"version\":7", "\"version\":0"),
            found.Replace("\"version\":0", "\"version\":1"),
            found.Replace("\"prior\":" + Empty, "\"prior\":" + Fields(Input)),
            found.Replace("\"prior\":null", "\"prior\":" + Empty),
            found.Replace("\"prior\":null", "\"prior\":null,\"path\":\"x\""),
            found.Replace("\"goal\":\"\"", "\"goal\":null"),
            found.Replace("\"goal\":\"\"", "\"goal\":\"\",\"other\":1"),
            found.Replace("\"opponent\"", "\"session\""),
            found.Replace("\"session\":\"\",", ""),
            found.Replace(B, A), found.Replace(B64(Input), "YR=="), found.Replace(B64(Input), "/w=="),
            found.Replace(B64(Input), B64("a\u2029")), found.Replace(B64(Input), B64(new string('x',81))),
            found.Replace(B64(Input), B64(" x"))
        }) Reject(() => Read("find", bad));
        string saved = "{\"recordings\":2,\"fingerprint\":\"" + A + "\",\"version\":9}";
        Check(Read("annotate", saved, 9).Revision == 9);
        Reject(() => Read("annotate", saved));
        Reject(() => Read("annotate", saved.Replace(":9", ":0"),0));
        Reject(() => Read("annotate", saved.Replace(":2", ":0"),9));
        Reject(() => Read("annotate", saved.Replace(A, "wrong"),9));
        Reject(() => Read("annotate", saved.Replace(":9", ":1000000000000"), 1000000000000L));
        Reject(() => Read("find", found.Replace("\"version\":7", "\"version\":1000000000000"), 1000000000000L));
        Reject(() => Read("query", saved,9));
        Reject(() => Read("annotate", Found(false)));
        var page = new StringBuilder("{\"offset\":0,\"recordings\":43,\"matched\":21,\"rows\":[");
        for (int i = 0; i < 20; i++)
        {
            if (i != 0) page.Append(',');
            page.Append(Row(i.ToString("x64"), true));
        }
        Check(Read("find", page + "]}", 64).Rows.Count == 20);
        Reject(() => Read("find", page + "," + Row(A,true) + "]}", 64));
        Check(Read("find", "{\"offset\":20,\"recordings\":43,\"matched\":21,\"rows\":[" +
                   Row(A,true) + "]}", 64).Rows.Count == 1);
        foreach (string op in new[] { "find", "annotate" })
        {
            Check(Failure(op, "STALE", "true", "stale").State == "failed");
            Check(Failure(op, "CONFLICT", "false", "conflict").Hint == "conflict");
            Check(Failure(op, "DENIED", "false", "denied").Hint == "denied");
            Reject(() => Failure(op, "STALE", "false", "stale"));
            Reject(() => Failure(op, "CONFLICT", "true", "conflict"));
            Reject(() => Failure(op, "STALE", "true", "foreign"));
            Reject(() => Failure(op, "DENIED", "false", "denied\",\"extra\":\"x"));
        }
        Console.WriteLine("replies");
    }

    readonly BlockingCollection<Action> events = new BlockingCollection<Action>();
    readonly ManualResetEventSlim gate = new ManualResetEventSlim(true);
    readonly List<string> notices = new List<string>();
    readonly HashSet<string> operations = new HashSet<string>();
    readonly StatusReply status = new StatusReply { Ok = true, ArchiveId = Id, RecordingCount = 2, Revision = 8 };
    readonly ImportController controller;
    int calls, writes, errors, picks;
    string failure, last;
    bool active = true;
    bool badReply;

    CatalogTests(bool twoPages = false)
    {
        if (twoPages) { status.RecordingCount = 21; status.Revision = 24; }
        controller = new ImportController(Exchange, () => { picks++; return null; }, () => active,
            json => { notices.Add(json); last = json; }, waiting => { }, () => errors++);
        SetSynchronizationContext(this);
        Open();
    }

    public override void Post(SendOrPostCallback callback, object data)
    {
        events.Add(() => callback(data));
    }

    void Pump(Func<bool> done)
    {
        var clock = Stopwatch.StartNew();
        while (!done())
        {
            Action callback;
            if (clock.ElapsedMilliseconds > 21000 || !events.TryTake(out callback, 20000))
                throw new Exception("event timeout");
            callback();
        }
    }

    void Open()
    {
        controller.Open(status);
        Pump(() => !controller.Busy);
        Check(last.Contains("\"type\":\"library\""));
    }

    void Action(string message)
    {
        controller.Handle(message);
        Pump(() => !controller.Busy);
    }

    LibraryReply Exchange(string op, string id, StatusReply snapshot, string body)
    {
        Interlocked.Increment(ref calls);
        gate.Wait();
        Check(operations.Add(id));
        string wire = Encoding.ASCII.GetString(DesktopProtocol.LibraryRequest(op, id, snapshot, body));
        Check(wire.Contains("\"op\":\"library." + (op == "find" ? "query" : op) + "\""));
        if (snapshot.RecordingCount == 21)
        {
            if (op == "annotate")
            {
                writes++;
                Check(body == "{\"fingerprint\":\"" + A + "\",\"version\":0,\"labels\":" + Fields(Input) + "}");
                return Read(op, "{\"recordings\":21,\"fingerprint\":\"" + A + "\",\"version\":25}", 25);
            }
            bool rich = op == "find";
            bool next = body.StartsWith("{\"offset\":20,") || body == "{\"offset\":20}";
            var page = new StringBuilder("{\"offset\":" + (next ? 20 : 0) + ",\"recordings\":21," +
                (rich ? "\"matched\":21," : "") + "\"rows\":[");
            // Newly imported recordings on both pages have the same version (zero).
            for (int i = 0; i < (next ? 1 : 20); i++)
            {
                if (i != 0) page.Append(',');
                page.Append(Row(A, rich).Replace(A, next ? A : i.ToString("x64")));
            }
            return Read(op, page + "]}", 24);
        }
        if (op == "query") return Read(op, Found(false));
        if (op == "find")
        {
            Check(body == "{\"offset\":0,\"filters\":" + Empty + "}");
            return Read(op, Found(true));
        }
        Check(op == "annotate");
        writes++;
        Check(body == "{\"fingerprint\":\"" + A + "\",\"version\":0,\"labels\":" + Fields(Input) + "}");
        if (failure != null) return Failure(op, failure.ToUpperInvariant(), failure == "stale" ? "true" : "false", failure);
        return Read(op, "{\"recordings\":2,\"fingerprint\":\"" + (badReply ? B : A) + "\",\"version\":9}",9);
    }

    void NoWrite(string command, string hint)
    {
        int prior = calls;
        Action(command);
        Check(calls == prior && last.Contains("\"state\":\"failed\"") && last.Contains("\"hint\":\"" + hint + "\""));
    }

    void Flow()
    {
        NoWrite(Save(2,1,0,0), "stale");
        Action(Find(3));
        Check(last.Contains("\"state\":\"found\"") && last.Contains("\"seq\":3") &&
              last.Contains("\"matched\":2") && last.Contains("\"prior\":null") &&
              last.Contains(DesktopProtocol.FilenameJson(Input)) && !last.Contains(B64(Input)));
        int count = notices.Count;
        Action(Find(3));
        Check(notices.Count == count);
        NoWrite(Save(4,3,0,7), "stale");
        NoWrite(Save(5,3,2,0), "stale");
        Action(Find(6));
        NoWrite(Save(7,3,0,0), "stale");
        Action(Find(8));
        Open();
        NoWrite(Save(9,8,0,0), "stale");
        Action(Find(10));
        Action("library.pick");
        NoWrite(Save(11,10,0,0), "stale");
        status.ReadOnly = true;
        Action(Find(12));
        NoWrite(Save(13,12,0,0), "denied");
        status.ReadOnly = false;
        Action(Find(14));
        NoWrite(Save(15,14,1,7), "invalid");  // unchanged
        failure = "stale";
        Action(Save(16,14,0,0));
        failure = null;
        Check(last.Contains("\"hint\":\"stale\"") && status.Revision == 8);
        NoWrite(Save(17,14,0,0), "stale");
        Action(Find(18));
        failure = "denied";  // Legacy archive permits reads but refuses a label commit.
        Action(Save(19,18,0,0));
        Check(last.Contains("\"hint\":\"denied\"") && !last.Contains(B64(Input)) && status.Revision == 8);
        failure = null;
        NoWrite(Save(20,18,0,0), "stale");
        Action(Find(21));
        Action(Save(22,21,0,0));
        Check(writes == 3 && errors == 0 && status.RecordingCount == 2 && status.Revision == 9);
        Check(last.Contains("\"seq\":22") && last.Contains("\"state\":\"saved\"") && last.Contains(A));
        NoWrite(Save(23,21,0,0), "stale");
        Console.WriteLine("binding");
    }

    void Pages()
    {
        Action(Find(1));
        Check(last.Contains(new string('0',64)) && !last.Contains(A));
        Action("library.find:2:20:::");
        Check(last.Contains(A) && !last.Contains(new string('0',64)));
        NoWrite(Save(3,1,0,0), "stale");
        Action(Save(4,2,0,0));
        Check(writes == 1 && errors == 0 && status.Revision == 25 && last.Contains(A));
        Console.WriteLine("two pages");
    }

    void Occupied()
    {
        gate.Reset();
        controller.Handle(Find(1));
        Check(controller.Busy && controller.Listing);
        Check(BusyNotice("library.pick", 1) && picks == 0);
        controller.Handle(Save(2,1,0,0));
        Check(last.Contains("\"hint\":\"busy\""));
        gate.Set();
        Pump(() => !controller.Busy);
        Check(writes == 0 && last.Contains("\"seq\":1"));
        int count = notices.Count;
        Action(Save(2,1,0,0));
        Check(notices.Count == count && writes == 0);
        badReply = true;
        Action(Save(3,1,0,0));
        Check(writes == 1 && errors == 1 && status.Revision == 8 && notices.Count == count);
        Console.WriteLine("overlap");
    }

    void LegacyPage()
    {
        gate.Reset();
        int before = notices.Count;
        controller.Handle("library.next");
        Check(controller.Busy && controller.Listing);
        controller.Handle("library.next");
        controller.Handle("library.pick");
        Check(notices.Count == before && picks == 0);
        gate.Set();
        Pump(() => !controller.Busy);
        Check(notices.Count == before + 1 && last.Contains("\"offset\":20,") &&
            !controller.Listing && picks == 0 && errors == 0);
        Console.WriteLine("legacy page");
    }

    void Inactive()
    {
        gate.Reset();
        controller.Handle(Find(1));
        int count = notices.Count;
        active = false;
        gate.Set();
        Pump(() => !controller.Busy);
        Check(notices.Count == count && errors == 0);
        active = true;
        NoWrite(Save(2,1,0,0), "stale");
        Console.WriteLine("inactive");
    }

    bool BusyNotice(string command, int sequence)
    {
        int before = notices.Count;
        controller.Handle(command);
        bool responded = notices.Count == before + 1 &&
            last == ImportController.Notification(sequence, new LibraryReply { State = "failed", Hint = "busy" });
        Console.WriteLine(command + (responded ? " busy" : " missing busy"));
        return responded;
    }

    bool Timeout(bool write)
    {
        // A UI timer can release the previous list while the pipe is draining.
        // Keep each legacy page turn in bounds on the 21-recording fixture.
        string turn = write ? "library.prev" : "library.next";
        if (write)
        {
            Action("library.next");
            Action("library.find:1:20:::");
        }
        gate.Reset();
        controller.Handle(write ? Save(2,1,0,0) : Find(1));
        Pump(() => last.Contains("\"hint\":\"timeout\""));
        Check(controller.Busy && controller.Listing);
        int pendingCalls = calls;
        bool pickBusy = BusyNotice("library.pick", 1);
        bool pageBusy = BusyNotice(turn, 2);
        controller.Handle(Find(3));
        Check(last == "{\"type\":\"catalog\",\"seq\":3,\"state\":\"failed\",\"hint\":\"busy\"}");
        Console.WriteLine("library.find busy");
        int count = notices.Count;
        controller.Handle(Find(3)); // no replay
        controller.Handle("library.import:managed"); // no selection
        controller.Handle("library.cancel");
        Check(notices.Count == count && calls == pendingCalls && picks == 0 && controller.Busy && controller.Listing);
        gate.Set();
        Pump(() => !controller.Busy);
        Check(notices.Count == count && calls == pendingCalls && writes == (write ? 1 : 0) &&
            errors == 0 && status.Revision == 24 && !controller.Listing);
        NoWrite(Save(4,1,0,0), "stale");
        Action("library.pick");
        Check(picks == 1 && last.Contains("\"state\":\"cancelled\""));
        Action(turn);
        Check(last.Contains("\"type\":\"library\"") && last.Contains(write ? "\"offset\":0," : "\"offset\":20,"));
        Action(Find(5));
        Check(last.Contains("\"state\":\"found\"") && errors == 0);
        Console.WriteLine(write ? "save timeout" : "query timeout");
        return pickBusy && pageBusy;
    }

    static void Main(string[] args)
    {
        ValidActions();
        Replies();
        new CatalogTests().Flow();
        new CatalogTests(true).Pages();
        new CatalogTests().Occupied();
        new CatalogTests(true).LegacyPage();
        new CatalogTests().Inactive();
        if (args.Length != 0)
        {
            bool query = new CatalogTests(true).Timeout(false);
            bool write = new CatalogTests(true).Timeout(true);
            Check(query && write);
        }
        Console.WriteLine("checks=" + checks);
    }
}
