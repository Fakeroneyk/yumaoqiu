using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;

// Real C#5 host and protocol. Script only the returned picker path, pipe and UI queue.
// Each source operation uses a fresh host-generated ID and a fresh page sequence.
internal sealed class SourceTests : SynchronizationContext
{
    const string Origin = "https://studio.invalid/";
    const string PathValue = @"D:\private\移动后.mp4";
    const string Cancelled = "{\"state\":\"cancelled\"}";
    const string Running = "{\"state\":\"running\",\"phase\":\"hash\",\"done\":1,\"total\":555}";
    const string Empty = "{\"session\":\"\",\"opponent\":\"\",\"goal\":\"\"}";
    static readonly string A = new string('a',64), B = new string('b',64), C = new string('c',64);
    static readonly string Id = new string('d',32);
    static int checks;

    static void Check(bool valid)
    {
        if (!valid) throw new Exception("check " + (checks + 1));
        Interlocked.Increment(ref checks);
    }

    static void Reject(Action action)
    {
        try { action(); }
        catch (InvalidDataException) { Check(true); return; }
        throw new Exception("accepted " + (checks + 1));
    }

    static string Encoded(string text)
    {
        return Convert.ToBase64String(Encoding.UTF8.GetBytes(text));
    }

    static string Selected()
    {
        return "{\"name\":\"" + Encoded("移动后.mp4") + "\",\"size\":555,\"free\":999,\"copyBytes\":0}";
    }

    static string Completed(string state, string fp)
    {
        return "{\"state\":\"" + state + "\",\"recordings\":3,\"mode\":\"reference\",\"fingerprint\":\"" + fp + "\"}";
    }

    static LibraryReply Read(string op, string json, long rev = 6)
    {
        string wire = "{\"id\":\"" + Id + "\",\"ok\":true,\"rev\":" + rev + ",\"result\":" + json + "}\n";
        return Decode(op,wire);
    }

    static LibraryReply Failure(string op,string code,string hint,bool retry)
    {
        return Decode(op,"{\"id\":\"" + Id + "\",\"ok\":false,\"error\":\"" + code +
            "\",\"hint\":\"" + hint + "\",\"retry\":" + (retry ? "true" : "false") + "}\n");
    }

    static LibraryReply Decode(string op,string wire)
    {
        return DesktopProtocol.ReadLibrary(new MemoryStream(Encoding.ASCII.GetBytes(wire)), Id, op);
    }

    static void Commands()
    {
        foreach (var good in new[] { "library.verify:2:1:0", "library.locate:2147483647:2147483646:19",
            "library.relink:7:6", "library.stop:1", "library.stop:2147483647" })
        {
            Check(DesktopProtocol.Accepts(Origin,Origin,good));
            Check(!DesktopProtocol.Accepts(Origin,"file:///test",good));
            Check(!DesktopProtocol.Accepts("about:blank",Origin,good));
            Check(!DesktopProtocol.LibraryAction(good + ":"));
            Check(!DesktopProtocol.LibraryAction(good + "\n"));
        }
        foreach (var action in new[] { "library.verify", "library.locate" })
        {
            foreach (var bad in new[] { "", ":1:1:1", ":3:4:1", ":2:0:1", ":03:2:1", ":3:01:1", ":3:2:01",
                ":3:1:20", ":3:1:-1", ":3:1:+1", ":3:1: 1", ":2147483648:1:0", ":2:1:0:" + A,
                ":2:1:0:" + PathValue, ":2:1:0:0", ":2:1:\u0661", ":2:1:0\0", ":2:1:" })
                Check(!DesktopProtocol.LibraryAction(action + bad));
        }
        foreach (var bad in new[] { "relink", "relink:1:1", "relink:1:2", "relink:2:0", "relink:1",
            "relink:2:" + Id, "relink:2:01", "stop:0", "stop:01", "stop:-1", "stop:2:1",
            "stop:" + Id, "stop:2147483648", "stop:1\n", "Verify:4:3:2", "locate:" + PathValue })
            Check(!DesktopProtocol.LibraryAction("library." + bad));
        Check(DesktopProtocol.AllowedDuringRequest("library.cancel",false));
        Check(!DesktopProtocol.AllowedDuringRequest("library.cancel",true));
        foreach (var action in new[] { "library.pick", "library.next", "library.prev", "library.find:1:0:::",
            "library.annotate:2:1:0:0:::", "library.relink:3:2", "library.locate:2:1:0", "library.verify:2:1:0",
            "library.stop:2147483647" })
        {
            Check(DesktopProtocol.AllowedDuringRequest(action,true));
            Check(!DesktopProtocol.AllowedDuringRequest(action,false));
        }
        foreach (var blocked in new[] { "library.stop:01", "library.stop", "library.relink:3:2:0",
            "library.cancel:1", "library.import:reference", "library.import:managed", "library.pick:1",
            "archive.status", "privacy.set:on", "privacy.set:off", "ui.ready", null })
        {
            Check(!DesktopProtocol.AllowedDuringRequest(blocked,false));
            Check(!DesktopProtocol.AllowedDuringRequest(blocked,true));
        }
        Console.WriteLine("commands");
    }

    static void Replies()
    {
        string selected = Selected(), good = Completed("verified",A);
        Check(Read("locate",selected).Name == "移动后.mp4");
        foreach (string bad in new[] { selected.Replace(":0",":1"), selected.Replace("555","false"),
            selected.Replace("555","0"), selected.Replace("555","555,\"size\":555"),
            selected.Replace(Encoded("移动后.mp4"),Encoded(PathValue)), selected.Replace("999","-1"),
            selected.Replace("copyBytes","other"), selected.Replace(Encoded("移动后.mp4"),"YR=="),
            selected.Replace(",\"free\":999",""), Running, Cancelled, good })
            Reject(() => Read("locate",bad));
        foreach (string op in new[] { "verify", "relink" })
        {
            bool write = op == "relink";
            string expected = write ? "relinked" : "verified";
            string terminal = Completed(expected,A);
            Check(Read(op,terminal).State == expected);
            Check(Read(op,Running).Phase == "hash");
            Check(Read(op,Cancelled).State == "cancelled");
            foreach (string bad in new[] { selected, Completed(write ? "verified" : "relinked",A),
                Completed("duplicate",A), Completed("added",A), terminal.Replace("reference","managed"),
                terminal.Replace(A,Id), terminal.Replace(A,A.ToUpperInvariant()), terminal.Replace(":3",":false"),
                terminal.Replace(":3",":0"), terminal.Replace(":3",":3,\"recordings\":3"),
                terminal.Replace(":3",":3,\"token\":\"x\""), Running.Replace("hash","copy"),
                Running.Replace("hash","verify"), Running.Replace("555","0") })
                Reject(() => Read(op,bad));
            Reject(() => Read(op,terminal,1000000000000L));
        }
        foreach (var phase in new[] { "probe", "retry", "commit" })
        {
            string value = Running.Replace("hash",phase).Replace("555","0").Replace(":1",":0");
            Check(Read("relink",value).Phase == phase);
            Reject(() => Read("verify",value));
        }
        foreach (var op in new[] { "cancel", "progress" })
        {
            Check(Read(op,good).State=="verified");
            Check(Read(op,Completed("relinked",A)).State=="relinked");
            Reject(() => Read(op,good.Replace("reference","managed")));
        }
        foreach (var op in new[] { "import", "prepare", "find", "annotate", "query" })
        {
            Reject(() => Read(op,good));
            Reject(() => Read(op,Completed("relinked",A)));
        }
        Check(Failure("verify","MISSING","origin",true).State == "failed");
        Check(Failure("progress","UNAVAILABLE","origin",true).Hint == "origin");
        Reject(() => Failure("verify","DENIED","origin",false));
        Reject(() => Failure("verify","MISSING","origin",false));
        Reject(() => Failure("prepare","MISSING","origin",true));
        Reject(() => Failure("progress","UNAVAILABLE","origin",false));
        Console.WriteLine("replies");
    }

    readonly BlockingCollection<Action> queue = new BlockingCollection<Action>();
    readonly HashSet<string> ids = new HashSet<string>();
    readonly List<string> notes = new List<string>();
    readonly StatusReply archive = new StatusReply { Ok=true, ArchiveId=Id, RecordingCount=3, Revision=6 };
    readonly ImportController host;
    readonly ManualResetEventSlim entered = new ManualResetEventSlim(false);
    readonly ManualResetEventSlim gate = new ManualResetEventSlim(true);
    string job, selection, mode = "", file = PathValue, last = "";
    bool active = true, deadline;
    int calls, picks, writes, errors, stopped, monitors;
    string target = A;

    SourceTests()
    {
        SetSynchronizationContext(this);
        host = new ImportController(Exchange, () => { ++picks; return file; }, () => active, Notice,
            waiting => { Check(deadline != waiting); deadline = waiting; }, () => errors++);
        Open();
    }

    public override void Post(SendOrPostCallback callback, object state)
    {
        queue.Add(() => callback(state));
    }

    void Notice(string text)
    {
        Check(!text.Contains("private") && !text.Contains(Encoded(PathValue)));
        notes.Add(text);
        last = text;
    }

    void Pump(Func<bool> until)
    {
        var clock = Stopwatch.StartNew();
        while (!until())
        {
            Action next;
            if (clock.ElapsedMilliseconds > 5000 || !queue.TryTake(out next, 4900))
                throw new TimeoutException("timed out at check " + checks);
            next();
        }
    }

    void Drain()
    {
        Pump(() => !host.Busy);
        Check(!deadline && !host.SourceRunning);
    }

    void Open()
    {
        host.Open(archive);
        Drain();
        Check(last.Contains("\"type\":\"library\""));
    }

    void Find(int seq)
    {
        host.Handle("library.find:" + seq + ":0:::");
        Drain();
        Check(last.Contains("\"state\":\"found\"") && last.Contains("\"seq\":" + seq + ","));
    }

    string Table(bool find)
    {
        var result = new StringBuilder("{\"recordings\":3,\"offset\":0,");
        if (find) result.Append("\"matched\":3,");
        result.Append("\"rows\":[");
        foreach (string fp in new[] { A,B,C })
        {
            if (fp != A) result.Append(",");
            result.Append("{\"name\":\"" + Encoded("同名.mp4") + "\",\"mode\":\"" +
                (fp==C ? "managed" : "reference") + "\",\"size\":555,\"fingerprint\":\"" + fp + "\"");
            if (find) result.Append(",\"version\":0,\"prior\":null,\"labels\":" + Empty);
            result.Append("}");
        }
        return result.Append("]}").ToString();
    }

    LibraryReply Exchange(string op, string id, StatusReply current, string body)
    {
        Interlocked.Increment(ref calls);
        Check(ids.Add(id) && Object.ReferenceEquals(archive,current));
        string wire = Encoding.ASCII.GetString(DesktopProtocol.LibraryRequest(op,id,current,body));
        Check(wire.Contains("\"op\":\"library." + (op == "find" ? "query" : op) + "\""));
        if (op == "query" || op == "find") return Read(op,Table(op=="find"),current.Revision);
        Check(deadline);
        entered.Set();
        Check(gate.Wait(3200));
        string expected = "\"fingerprint\":\"" + target + "\"";
        if (op == "prepare")
        {
            selection = id;
            return Read(op,Selected(),current.Revision);
        }
        if (op == "locate")
        {
            Check(body == "{\"path\":\"" + Encoded(file) + "\"," + expected + "}");
            selection = id;
            if (mode=="changed") return Failure(op,"CONFLICT","changed",false);
            if (mode=="bad-size") return Read(op,Selected().Replace("555","554"));
            if (mode=="bad-name") return Read(op,Selected().Replace(Encoded("移动后.mp4"),Encoded("错片.mp4")));
            return Read(op,Selected(),current.Revision);
        }
        if (op == "cancel" || op == "progress")
        {
            if (op=="cancel") ++stopped;
            else ++monitors;
            Check(body=="{\"operation\":\"" + (job ?? selection) + "\"}");
            if (mode=="delay-stop") return Read(op,op=="cancel" ? Running : Cancelled,current.Revision);
            if (mode=="poll-unverified") return Failure(op,"UNAVAILABLE","unverified",true);
            if (mode=="poll-phase") return Read(op,Running.Replace("hash","copy"),current.Revision);
            if (mode=="poll-size") return Read(op,Running.Replace("555","444"),current.Revision);
            if (mode=="poll-rev") return Read(op,Running,current.Revision+1);
            if (mode=="poll-kind") return Read(op,Completed("duplicate",target),current.Revision);
            if (op=="cancel" && mode!="late") return Read(op,Cancelled,current.Revision);
        }
        else
        {
            job = id;
            if (op=="relink")
            {
                ++writes;
                Check(body=="{\"selection\":\"" + selection + "\"," + expected + "}");
                if (mode=="expired") return Failure(op,"DENIED","expired",false);
                if (mode=="wrong-file") return Failure(op,"CONFLICT","changed",false);
            }
            else Check(op=="verify" && body=="{" + expected + "}");
            if (mode=="missing") return Failure(op,"MISSING","missing",true);
            if (mode=="running" || mode=="late" || mode=="delay-stop" || mode.StartsWith("poll-",StringComparison.Ordinal))
                return Read(op,Running,current.Revision);
        }
        bool write = op=="relink" || (writes>0 && op!="verify");
        string completed = Completed(write ? "relinked" : "verified",mode=="bad-id" ? B : target);
        if (mode=="bad-count") completed = completed.Replace(":3",":4");
        return Read(op,completed,current.Revision+(write ? 1 : 0)+(mode=="bad-rev" ? 1 : 0));
    }

    static string Start(int seq,string state)
    {
        return "{\"type\":\"source\",\"seq\":" + seq + ",\"state\":\"" + state + "\"";
    }

    void Source(int seq,string state,string extra="")
    {
        Check(last==Start(seq,state) + extra + "}");
    }

    void Denied(string action, int seq, string hint)
    {
        int oldCalls = calls, oldPicks = picks;
        host.Handle("library." + action);
        Source(seq,"failed",",\"hint\":\"" + hint + "\"");
        Check(oldCalls==calls && oldPicks==picks);
    }

    void Ignore(string action)
    {
        int oldCalls = calls, oldPicks = picks, count = notes.Count;
        host.Handle("library." + action);
        Check(oldCalls==calls && oldPicks==picks && count==notes.Count);
    }

    void Select(int seq, int find=1, int row=0)
    {
        host.Handle("library.locate:" + seq + ":" + find + ":" + row);
        Pump(() => errors>0 || last.StartsWith(Start(seq,"selected"),StringComparison.Ordinal));
        Check(host.Busy && !deadline && !host.SourceRunning && errors==0);
        Source(seq,"selected",",\"name\":" + DesktopProtocol.FilenameJson("移动后.mp4") +
            ",\"size\":555,\"fingerprint\":\"" + target + "\"");
    }

    void Complete(int seq,bool write)
    {
        Drain();
        Check(errors==0);
        Source(seq,write ? "relinked" : "verified",",\"fingerprint\":\"" + target +
            "\",\"rev\":" + archive.Revision + ",\"recordings\":3");
    }

    void Lifecycle()
    {
        Denied("verify:2:1:0",2,"stale");
        Find(3);
        Denied("locate:4:3:2",4,"denied");
        Denied("verify:5:3:2",5,"denied");
        Denied("verify:6:3:3",6,"stale");
        Find(7);
        Denied("locate:8:3:0",8,"stale");
        Ignore("verify:8:7:0");
        Open();
        Denied("verify:9:7:0",9,"stale");
        Find(10);
        archive.ReadOnly = true;
        Denied("locate:11:10:0",11,"denied");
        host.Handle("library.verify:12:10:0");
        Complete(12,false);
        Check(archive.Revision==6);
        archive.ReadOnly = false;
        mode = "missing";
        host.Handle("library.verify:13:10:0");
        Drain();
        Source(13,"failed",",\"hint\":\"missing\"");
        mode = "changed";
        host.Handle("library.locate:14:10:0");
        Drain();
        Source(14,"failed",",\"hint\":\"changed\"");
        file = null;
        host.Handle("library.locate:15:10:0");
        Drain();
        Source(15,"cancelled");
        file = @"\\?\D:\x.mp4";
        host.Handle("library.locate:16:10:0");
        Drain();
        Source(16,"failed",",\"hint\":\"invalid\"");
        file = PathValue;
        target = B;
        mode = "";
        Select(17,10,1);
        BusyPicker();
        Ignore("cancel");
        Ignore("import:managed");
        Ignore("import:reference");
        Ignore("stop:16");
        Ignore("stop:19");
        Ignore("relink:17:16");
        Denied("relink:18:14",18,"stale");
        Denied("verify:19:10:1",19,"busy");
        host.Handle("library.find:20:0:::");
        Check(last=="{\"type\":\"catalog\",\"seq\":20,\"state\":\"failed\",\"hint\":\"busy\"}");
        host.Open(archive);
        Check(host.Busy && writes==0);
        host.Handle("library.relink:21:17");
        Complete(21,true);
        Check(writes==1 && archive.Revision==7 && stopped==0);
        Ignore("relink:21:17");
        Denied("verify:22:10:1",22,"stale");
        Denied("relink:23:17",23,"stale");
        Find(24);
        host.Handle("library.verify:25:24:1");
        Complete(25,false);
        Console.WriteLine("binding and lifecycle");
    }

    void Abandon()
    {
        Find(1);
        Select(2);
        host.Handle("library.stop:2");
        Drain();
        Source(2,"cancelled");
        Check(writes==0 && stopped==1);
        Ignore("stop:2");
        Denied("relink:3:2",3,"stale");
        Select(4);
        mode = "expired";
        host.Handle("library.relink:5:4");
        Drain();
        Source(5,"failed",",\"hint\":\"expired\"");
        Denied("relink:6:4",6,"stale");
        Select(7);
        mode = "wrong-file";
        host.Handle("library.relink:8:7");
        Drain();
        Source(8,"failed",",\"hint\":\"changed\"");
        Check(archive.Revision==6 && writes==2 && errors==0);
        host.Handle("library.verify:9:1:0");
        Complete(9,false);
        Console.WriteLine("revoke and retry");
    }

    void Mixed()
    {
        Find(1);
        host.Handle("library.pick");
        Pump(() => last.Contains("\"state\":\"selected\""));
        Check(host.Busy);
        Denied("relink:2:1",2,"busy");
        Denied("verify:3:1:0",3,"busy");
        Ignore("stop:1");
        host.Handle("library.cancel");
        Drain();
        Check(stopped==1 && writes==0 && errors==0 && last.Contains("\"type\":\"import\""));
        Console.WriteLine("disjoint grants");
    }

    void RejectImportHintOnRevoke(bool pending)
    {
        Find(1);
        mode = "poll-unverified";
        if (pending)
        {
            gate.Reset();
            host.Handle("library.locate:2:1:0");
            Pump(() => deadline);
        }
        else Select(2);
        int count = notes.Count;
        host.Handle("library.stop:2");
        gate.Set();
        Drain();
        Check(stopped==1 && monitors==0 && writes==0 && picks==1);
        Check(errors==1 && notes.Count==count && archive.Revision==6);
        Denied("relink:3:2",3,"stale");
    }

    void RejectImportHintOnCancel(bool write)
    {
        Find(1);
        if (write) Select(2);
        mode = "poll-unverified";
        int count = notes.Count;
        host.Handle(write ? "library.relink:3:2" : "library.verify:3:1:0");
        Pump(() => last.StartsWith(Start(3,"running"),StringComparison.Ordinal));
        host.Handle("library.stop:3");
        Drain();
        Check(stopped==1 && monitors==0 && writes==(write ? 1 : 0));
        Check(errors==1 && notes.Count==count+1 && archive.Revision==6);
    }

    void StopLocate(bool slow)
    {
        Find(1);
        gate.Reset();
        host.Handle("library.locate:2:1:0");
        if (slow) Pump(() => deadline);
        host.Handle("library.stop:2");
        gate.Set();
        Drain();
        Source(2,"cancelled");
        Check(stopped==(slow ? 1 : 0) && picks==stopped && errors==0 && writes==0);
        Denied("relink:3:2",3,"stale");
        Console.WriteLine(slow ? "stop pending locate" : "stop before picker");
    }

    void BusyPicker()
    {
        int oldCalls = calls, oldPicks = picks, count = notes.Count;
        foreach (var action in new[] { "pick", "next", "prev" })
        {
            string input = "library." + action;
            if (!deadline || DesktopProtocol.AllowedDuringRequest(input, host.SourceRunning)) host.Handle(input);
            bool busy = notes.Count == ++count && last.Contains("\"type\":\"import\"") &&
                last.Contains("\"state\":\"failed\"") && last.Contains("\"hint\":\"busy\"");
            if (!busy) Console.WriteLine("missing busy " + action);
            Check(busy && oldCalls == calls && oldPicks == picks);
        }
    }

    void StopJob(bool write,bool late,bool stop)
    {
        Find(1);
        if (write) Select(2);
        mode = late ? "late" : "running";
        entered.Reset();
        gate.Reset();
        host.Handle(write ? "library.relink:3:2" : "library.verify:3:1:0");
        Check(deadline && host.Busy && host.SourceRunning && entered.Wait(3000));
        BusyPicker();
        Ignore("stop:2");
        Ignore("cancel");
        Denied("verify:4:1:1",4,"busy");
        host.Handle("library.find:5:0:::");
        Check(last=="{\"type\":\"catalog\",\"seq\":5,\"state\":\"failed\",\"hint\":\"busy\"}");
        if (stop) host.Handle("library.stop:3");
        gate.Set();
        Pump(() => last.StartsWith(Start(3,"running"),StringComparison.Ordinal));
        Source(3,"running",",\"phase\":\"hash\",\"done\":1,\"total\":555");
        if (stop) host.Handle("library.stop:3");
        Drain();
        if (stop && !late) Source(3,"cancelled");
        else Complete(3,write);
        Check(archive.Revision == (write && (late || !stop) ? 7 : 6));
        Check(stopped==(stop ? 1 : 0) && monitors==(stop ? 0 : 1) && errors==0 && writes==(write ? 1 : 0));
        Ignore("stop:3");
        Console.WriteLine((write ? "relink " : "verify ") + (late ? "late success" : stop ? "stop" : "finish"));
    }

    void Poll(bool write,string fault)
    {
        Find(1);
        if (write) Select(2);
        mode = fault;
        int count = notes.Count;
        host.Handle(write ? "library.relink:3:2" : "library.verify:3:1:0");
        Pump(() => last.StartsWith(Start(3,"running"),StringComparison.Ordinal));
        Ignore(write ? "relink:3:2" : "verify:3:1:0");
        if (fault=="delay-stop")
        {
            host.Handle("library.stop:3");
            Pump(() => notes.Count==count+2);
            host.Handle("library.stop:3");
            Drain();
            Source(3,"cancelled");
            Check(stopped==1 && errors==0);
            mode="";
            host.Handle("library.verify:4:1:0");
            Complete(4,false);
        }
        else
        {
            Drain();
            Check(notes.Count==count+1 && errors==1 && stopped==0);
        }
        Check(archive.Revision==6 && monitors==1 && writes==(write ? 1 : 0));
    }

    void RejectResult(string fault,bool writing)
    {
        Find(1);
        bool locating = fault=="bad-size" || fault=="bad-name";
        if (writing) Select(2);
        mode = fault;
        int count = notes.Count;
        host.Handle(locating ? "library.locate:3:1:0" : writing ? "library.relink:3:2" : "library.verify:3:1:0");
        Drain();
        Check(notes.Count==count && errors==1 && archive.Revision==6 && writes==(writing ? 1 : 0));
    }

    void Inactive()
    {
        Find(1);
        gate.Reset();
        int count = notes.Count;
        host.Handle("library.verify:2:1:0");
        active=false;
        gate.Set();
        Drain();
        Check(notes.Count==count && errors==0);
    }

    static void Main()
    {
        Commands();
        Replies();
        new SourceTests().Lifecycle();
        new SourceTests().Abandon();
        new SourceTests().Mixed();
        foreach (bool flag in new[] { false,true })
        {
            new SourceTests().StopLocate(flag);
            new SourceTests().RejectImportHintOnRevoke(flag);
            new SourceTests().RejectImportHintOnCancel(flag);
            new SourceTests().StopJob(flag,false,false);
            new SourceTests().StopJob(flag,false,true);
            new SourceTests().StopJob(flag,true,true);
            foreach (string fault in new[] { "delay-stop", "poll-phase", "poll-size", "poll-rev", "poll-kind", "poll-unverified" })
                new SourceTests().Poll(flag,fault);
            foreach (string bad in new[] { "bad-id","bad-rev","bad-count" })
                new SourceTests().RejectResult(bad,flag);
        }
        new SourceTests().RejectResult("bad-name",false);
        new SourceTests().RejectResult("bad-size",false);
        new SourceTests().Inactive();
        Console.WriteLine("delayed cancel, invalid polls, invalid results and inactive window");
        Console.WriteLine("checks=" + checks);
    }
}
