using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Threading;

// Real controller, CoreClient and pipes. Hold continuations in the UI queue
// to close or cancel precisely after the service finished but before delivery.
sealed class ControllerTests : SynchronizationContext, IDisposable
{
    readonly BlockingCollection<Action> work = new BlockingCollection<Action>();
    readonly List<string> notices = new List<string>();
    readonly CoreClient core;
    readonly ImportController catalog;
    readonly CameraController camera;
    readonly StatusReply status;
    readonly int ui = Thread.CurrentThread.ManagedThreadId;
    int errors;
    string token;
    bool enabled = true, staleHistory;

    static void Check(bool ok, string label)
    {
        if (!ok) throw new InvalidDataException(label);
    }

    public override void Post(SendOrPostCallback cb, object obj)
    {
        work.Add(() => cb(obj));
    }

    void Drain()
    {
        while (catalog.Busy || camera.Pending)
        {
            Action action;
            Check(work.TryTake(out action, 18000), "queue stalled");
            action();
            Check(errors == 0, "channel failure");
        }
    }

    void Delivery(string json)
    {
        Check(ui == Thread.CurrentThread.ManagedThreadId && enabled, "not current UI");
        if (json.Contains("\"type\":\"cameraGrant\""))
        {
            var next = json.Split('"')[9];
            Check(next != token && CameraQuery.Id(next), "grant");
            token = next;
        }
        else if (json.Contains("\"type\":\"camera\""))
        {
            Check(!json.Contains(status.ArchiveId) && !json.Contains("fingerprint") &&
                !json.Contains("operation") && !json.Contains("path") && !json.Contains("matrix"), "disclosure");
            notices.Add(json);
        }
    }

    ControllerTests(string path)
    {
        SetSynchronizationContext(this);
        core = new CoreClient(path);
        status = core.Query();
        catalog = new ImportController(core.Library, () => { throw new Exception("unexpected picker"); },
            () => enabled, Delivery, waiting => { throw new Exception("unexpected short deadline"); },
            () => errors++, (snapshot, fingerprint, clip, offset) =>
            {
                var page = core.History(snapshot, fingerprint, clip, offset);
                // Exercise invalidation by a late stale history reply without
                // mutating the pinned archive used for the two-window test.
                return staleHistory ? new HistoryPage { Hint = "stale" } : page;
            });
        camera = new CameraController(core, catalog, () => enabled, Delivery, () => errors++);
        catalog.Open(status);
        Drain();
        Check(status.Ok && status.Revision == 16, "startup");
    }

    void Bind(int seq)
    {
        string old = token;
        catalog.Handle("library.find:" + seq + ":0:::");
        Drain();
        Check(token != null && token != old, "no binding");
    }

    void Issue(string verb, int seq, string parent, string use = null)
    {
        var action = CameraAction.Parse("camera." + verb + ":" + seq + ":" + (use ?? token) +
            (parent == "" ? "" : ":" + parent));
        Check(action != null, "parse " + verb);
        camera.Handle(action, false);
    }

    string Read(string verb, int seq, string parent, string view)
    {
        int count = notices.Count;
        Issue(verb, seq, parent);
        Drain();
        Check(notices.Count == count + 1, "reply " + verb);
        string answer = notices[count];
        Check(answer.Contains("\"view\":\"" + view + "\"") && answer.Contains(token) &&
              answer.Contains("\"seq\":" + seq + ","), "result " + verb);
        return answer;
    }

    void Ignore(string verb, int seq, string parent, string use = null)
    {
        int count = notices.Count;
        Issue(verb, seq, parent, use);
        Check(notices.Count == count && !camera.Pending, "unexpected " + verb);
    }

    void Paging(string otherToken, string first)
    {
        Check(!status.ReadOnly && status.RecordingCount == 2, "role");
        Check(catalog.CameraTarget(1, 1).Fingerprint == first, "selection");
        Ignore("open", 2000000000, "1:1", otherToken);
        Ignore("open", 2000000000, "2:1");
        Ignore("open", 2000000000, "1:19");
        var latest = Read("open", 2, "1:1", "events");
        Check(latest.Contains("\"head\":16") && !latest.Contains(first), "opening");
        Ignore("open", 2000000000, "1:0");
        Ignore("events", 2000000000, "2");
        Ignore("scans", 2000000000, "2:0");
        Ignore("prev", 2000000000, "2");
        Ignore("back", 2000000000, "2");
        Ignore("next", 2000000000, "1");
        Ignore("close", 1, "");
        Read("next", 3, "2", "events");
        Ignore("anchors", 2000000000, "2:3");
        Read("anchors", 4, "3:3", "anchors");
        Ignore("scans", 2000000000, "4:0");
        Ignore("events", 2000000000, "4");
        Ignore("sections", 2000000000, "4");
        string anchor = Read("next", 5, "4", "anchors");
        Check(anchor.Contains("\"position\":4"), "last anchor");
        Ignore("next", 2000000000, "5");
        Check(Read("back", 6, "5", "events").Contains("\"offset\":4"), "second page");
        string final = Read("next", 7, "6", "events");
        Ignore("risks", 2000000000, "7:3");
        Read("scans", 8, "7:2", "scans");
        Check(Read("back", 9, "8", "events") == final.Replace("\"seq\":7,", "\"seq\":9,"), "third page");
        Read("sections", 10, "9", "sections");
        Ignore("anchors", 2000000000, "10:0");
        Ignore("sections", 2000000000, "10");
        Issue("close", 10, "");
        Check(!camera.Open, "close");
        Ignore("open", 2000000000, "1:1");
        string previous = token;
        Bind(11);
        Ignore("open", 2000000000, "11:0", previous);
        Check(Read("open", 12, "11:0", "events").Contains("\"head\":7"), "other clip");
        Issue("close", 12, "");
        Bind(13);
        var invalid = CameraAction.Parse("camera.open:2000000000:" + token + ":13:19");
        int before = notices.Count;
        camera.Handle(invalid, true);
        Check(notices.Count == before && !camera.Open, "blocked invalid open");
        catalog.Handle("library.history:14:13:1");
        Check(catalog.Busy, "history in flight");
        Ignore("open", 2000000000, "13:19");
        Issue("open", 2000000000, "13:1");
        Check(notices.Count == before + 1 && notices[before].Contains("busy") && !camera.Open,
            "busy valid open");
        Drain();
        Check(Read("open", 15, "13:1", "events").Contains("\"head\":16"), "after busy");
        Issue("close", 15, "");
        Bind(16);
        staleHistory = true;
        catalog.Handle("library.history:17:16:0");
        Drain();
        Check(catalog.CameraTarget(16, 0) == null, "late stale invalidation");
        Ignore("open", 2000000000, "16:19");
        before = notices.Count;
        Issue("open", 18, "16:0");
        Check(!camera.Open && notices.Count == before + 1 &&
            notices[before] == CameraNotice.Failed(18, "stale"), "late stale hint");
        Bind(19);
        Read("open", 20, "19:0", "events");
        Issue("close", 20, "");
    }

    void Late()
    {
        Check(status.ReadOnly, "reader");
        Issue("open", 2, "1:1");
        Action deliver;
        Check(work.TryTake(out deliver, 18000) && camera.Pending, "late continuation");
        Issue("close", 1, "");
        Issue("close", 2, "");
        deliver();
        Check(!camera.Pending && notices.Count == 1 &&
            notices[0] == "{\"type\":\"camera\",\"seq\":2,\"state\":\"cancelled\"}", "cancel late reply");
        Bind(3);
        Issue("open", 4, "3:1");
        camera.Dismiss();
        Drain();
        Check(notices.Count == 2 && notices[1].Contains("cancelled") && !camera.Open, "refresh");
        Bind(5);
        Issue("open", 6, "5:0");
        Check(work.TryTake(out deliver, 18000), "close continuation");
        enabled = false;
        camera.Dispose();
        deliver();
        Check(notices.Count == 2 && errors == 0, "reply after exit");
    }

    static void Syntax()
    {
        string t = new string('a', 32);
        foreach (string bad in new[] { null, "", "camera.", "camera.history", "camera.close:0:" + t,
            "camera.close:01:" + t, "camera.close:1:" + t + ":0", "camera.close:1:" + t + "\n",
            "camera.open:3:" + t + ":1:20", "camera.open:3:" + t + ":3:1", "camera.open:4:" + t + ":0:1",
            "camera.open:5:" + t + ":1:-1", "camera.open:2147483648:" + t + ":1:1",
            "camera.risks:2:" + t + ":1:4", "camera.back:9:" + t + ":2:1", "camera.close:2:" + t.ToUpperInvariant(),
            "camera.anchors:9:" + t + ":7", "camera.save:2:" + t + ":1", "camera.close:1:" + new string('a', 5000) })
            Check(CameraAction.Parse(bad) == null, "invalid command");
        Check(CameraAction.Parse("camera.open:2147483647:" + t + ":1:19") != null, "last sequence");
    }

    public void Dispose()
    {
        camera.Dispose();
        core.Dispose();
        work.Dispose();
    }

    public static int Main(string[] args)
    {
        try
        {
            Syntax();
            using (var a = new ControllerTests(args[0]))
            using (var b = new ControllerTests(args[0]))
            {
                b.Bind(1);
                SetSynchronizationContext(a);
                a.Bind(1);
                Check(a.token != b.token, "window-local binding");
                a.Paging(b.token, args[1]);
                SetSynchronizationContext(b);
                b.Late();
            }
            Console.WriteLine("syntax binding paging return cancellation late exit");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.GetType().Name + " " + ex.Message);
            return 1;
        }
    }
}
