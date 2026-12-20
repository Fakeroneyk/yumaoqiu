using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;

static class ClientTests
{
    static void Check(bool ok)
    {
        if (!ok) throw new InvalidDataException("unexpected page");
    }

    static void Reject<T>(Action run) where T : Exception
    {
        try { run(); }
        catch (T) { return; }
        throw new InvalidDataException("missing rejection");
    }

    static CameraQuery Page(StatusReply status, string fp, string view = "events", long? parent = null,
                            int offset = 0, int limit = 2)
    {
        return new CameraQuery(status, fp, view, parent, offset, limit);
    }

    static CameraPage Read(CameraBrowser view, CameraQuery query, CameraPage previous = null)
    {
        return view.LoadAsync(query, previous).GetAwaiter().GetResult();
    }

    static void Requests(StatusReply status, string fp)
    {
        string id = new string('a', 32), other = new string('b', 32);
        var q = Page(status, fp);
        Reject<InvalidDataException>(() => DesktopProtocol.CameraRequest(q, id, other, "camera.save"));
        Reject<InvalidDataException>(() => DesktopProtocol.CameraRequest(q, id, id, "library.progress"));
        Reject<InvalidDataException>(() => DesktopProtocol.CameraRequest(q, id, other, "camera.history"));
        Reject<InvalidDataException>(() => DesktopProtocol.CameraRequest(q, id, "", "library.cancel"));
        Reject<InvalidDataException>(() => Page(status, fp + "x"));
        Reject<InvalidDataException>(() => Page(status, fp, "events", 4));
        Reject<InvalidDataException>(() => Page(status, fp, "anchors"));
        Reject<InvalidDataException>(() => Page(status, fp, "events", null, 1));
        Reject<InvalidDataException>(() => Page(status, fp, "events", null, 0, 21));
        Reject<InvalidDataException>(() => Page(status, fp, "path"));
        Reject<InvalidDataException>(() => Page(status, fp, "risks", status.Revision+1));
    }

    static void ParentConstraints(StatusReply status, string fp, CameraPage scan, CameraPage survey)
    {
        Func<string,long,int,CameraPage> child = (name,rev,offset) =>
            new CameraPage(Page(status, fp, name, rev, offset, 1)) {
                State = "history", Availability = "available", Summary = scan.Summary, Total = rev == 9 ? 5 : 3 };
        var first = child("anchors",9,0);
        var next = child("anchors",9,1);
        first.Rows.Add(new CameraRow { Position = 0, Pts = 15000 });
        next.Rows.Add(new CameraRow { Position = 1, Pts = 25000 });
        var parent = new CameraPage(survey.Query) { State = "history", Summary = survey.Summary };
        parent.Rows.Add(new CameraRow { Kind = "survey", Revision = 9, Anchors = 5,
            Span = new CameraSpan { First = 15000, Stop = 45000 } });
        first.Validate();
        next.Validate();
        first.CheckRelated(parent);
        next.CheckRelated(first);
        next.Rows[0].Pts = 15000;
        Reject<InvalidDataException>(() => next.CheckRelated(first));
        next.Rows[0].Pts = 45000;
        Reject<InvalidDataException>(() => next.CheckRelated(first));
        var opinion = child("opinions",11,0);
        var wrong = child("opinions",11,1);
        opinion.Rows.Add(new CameraRow { Position = 0, Level = "FINE" });
        wrong.Rows.Add(new CameraRow { Position = 1, Level = "NORMAL" });
        opinion.CheckRelated(scan);
        Reject<InvalidDataException>(() => wrong.CheckRelated(opinion));
    }

    static void Offline(string work, string fp, string other)
    {
        using (var primary = new CoreClient(work))
        using (var secondary = new CoreClient(work))
        using (var first = new CameraBrowser(primary))
        using (var second = new CameraBrowser(secondary))
        {
            var writer = primary.Query();
            var reader = secondary.Query();
            Check(writer.Ok && reader.Ok && reader.ReadOnly && !writer.ReadOnly &&
                  writer.Revision == 16 && reader.Revision == 16 && writer.ArchiveId == reader.ArchiveId);
            Requests(writer, fp);
            var expected = new long[] { 16,15,14,13,12,11,10,9,8,6,4 };
            var edges = new int[] { 0,7,10,13,20,22,25,31,34,36,41 };
            CameraPage previous = null, scan = null, survey = null;
            for (int i = 0; i < expected.Length; i += 2)
            {
                var query = Page(reader, fp, "events", null, i);
                var reply = Read(second, query, previous);
                Check(second.IsCurrent(reply, reader, fp) && !second.IsCurrent(previous, reader, fp) &&
                      !second.IsCurrent(reply, reader, other) && !first.IsCurrent(reply, writer, fp));
                Check(reply.Availability == "available" && reply.Summary.Head == 16 &&
                    reply.Summary.First == 9000 && reply.Summary.End == 214000 && reply.Summary.Links == 1 &&
                    reply.Rows.Select(r => r.Revision).SequenceEqual(expected.Skip(i).Take(2)));
                if (i == 0) Check(reply.Rows[1].Edit == 14);
                if (i == 2) Check(reply.Rows[0].Undone && !reply.Rows[1].Undone && reply.Rows[1].Scan == 11);
                if (i == 4) scan = reply;
                if (i == 6)
                {
                    survey = reply;
                    Check(reply.Rows[0].Review == 3 && reply.Rows[0].Survey == 9 && !reply.Rows[1].Retained);
                }
                previous = reply;
            }
            Check(Read(second, Page(reader, fp, "events", null, 8), previous).Rows.Count == 2);
            previous = null;
            for (int i = 0; i < 10; i += 2)
            {
                var parts = Read(second, Page(reader, fp, "sections", null, i), previous);
                Check(parts.Total == 10 && parts.Rows[0].Start == edges[i] && parts.Rows[1].Stop == edges[i+2]);
                previous = parts;
            }
            Check(previous.Rows[1].Span.Stop == null);
            ParentConstraints(reader, fp, scan, survey);
            Reject<InvalidDataException>(() => Read(second, Page(reader, fp, "anchors", 9)));
            Reject<InvalidDataException>(() => Read(second, Page(reader, fp, "sections", null, 2)));
            foreach (string child in new[] { "scans","stable","risks","opinions","anchors" })
            {
                long rev = child == "anchors" ? 9 : 11;
                int count = rev == 9 ? 5 : child == "stable" ? 0 : 3;
                var parent = rev == 9 ? survey : scan;
                for (int i = 0; i < Math.Max(count,1); i += 2)
                {
                    var page = Read(second, Page(reader, fp, child, rev, i), parent);
                    parent = page;
                    Check(page.Total == count && page.Rows.Count == Math.Min(2, count-i));
                    if (child == "opinions" && i == 0) Check(page.Rows[0].Cut == 45000);
                    if (child == "anchors" && i == 4) Check(page.Rows[0].Pts == 209000);
                }
            }
            var b = Read(first, Page(writer, other));
            Check(b.Rows.Count == 2 && b.Rows[0].Revision == 7 && b.Summary.Sections == 3);
            Check(Read(first, Page(writer, other, "sections", null, 0, 20)).Rows.Count == 3);
            Reject<InvalidDataException>(() => first.LoadAsync(Page(writer, fp, "anchors", 9), survey));
            Reject<InvalidDataException>(() => b.CheckRelated(survey));
            Reject<InvalidDataException>(() => survey.CheckRelated(survey));
            Reject<InvalidDataException>(() => Read(second, Page(reader, fp, "anchors", 9), scan));
            Check(Read(second, Page(reader, fp, "risks", 5)).Error == "INVALID");
            Check(Read(second, Page(reader, new string('0',64))).Error == "MISSING");
            var gone = new CancellationTokenSource();
            gone.Cancel();
            Reject<OperationCanceledException>(() => primary.CameraAsync(Page(writer, fp), gone.Token).GetAwaiter().GetResult());
            gone.Dispose();
            var again = Read(first, Page(writer, fp));
            Check(again.Total == 11 && first.IsCurrent(again, writer, fp));
            first.Cancel();
            Check(!first.IsCurrent(again, writer, fp));
            second.Dispose();
            Reject<ObjectDisposedException>(() => second.LoadAsync(Page(reader, fp)));
            Console.WriteLine("offline 11 2 10 3 7");
        }
        using (var opened = new CoreClient(work)) Check(!opened.Query().ReadOnly);
    }

    static void Advance(string work, string fp, string other)
    {
        using (var writer = new CoreClient(work))
        using (var reader = new CoreClient(work))
        using (var view = new CameraBrowser(reader))
        {
            var head = writer.Query();
            var status = reader.Query();
            Check(!head.ReadOnly && status.ReadOnly);
            var old = Page(status, fp);
            var earlier = Read(view, old);
            Check(earlier.Total == 11 && view.IsCurrent(earlier, status, fp));
            string change = "{\"fingerprint\":\"" + other + "\",\"version\":0,\"labels\":" +
                "{\"session\":\"YQ==\",\"opponent\":\"\",\"goal\":\"\"}}";
            var update = writer.Library("annotate", Guid.NewGuid().ToString("N"), head, change);
            Check(update.Revision == 17);
            var stale = Read(view, old);
            Check(stale.Error == "STALE" && stale.Retry && stale.Rows.Count == 0);
            var refreshed = reader.Query();
            Check(!view.IsCurrent(earlier, refreshed, fp) && !view.IsCurrent(earlier, status, fp));
            var next = Read(view, Page(refreshed, fp));
            Check(next.Query.Revision == 17 && next.Summary.Head == 16);
            Console.WriteLine("stale 16 17");
        }
    }

    static void LongRun(string work, string fp)
    {
        using (var core = new CoreClient(work))
        using (var view = new CameraBrowser(core))
        {
            var s = core.Query();
            Check(s.Revision == 2);
            var q = Page(s, fp);
            var pending = view.LoadAsync(q);
            Thread.Sleep(650);
            Check(!pending.IsCompleted);
            Reject<InvalidOperationException>(() => core.Query());
            var timer = Stopwatch.StartNew();
            view.Cancel();
            Reject<OperationCanceledException>(() => pending.GetAwaiter().GetResult());
            long cancel = timer.ElapsedMilliseconds;
            var replaced = view.LoadAsync(q);
            Thread.Sleep(500);
            Check(!replaced.IsCompleted);
            var replacement = view.LoadAsync(Page(s, new string('0',64)));
            Reject<OperationCanceledException>(() => replaced.GetAwaiter().GetResult());
            Check(replacement.GetAwaiter().GetResult().Error == "MISSING");
            timer.Restart();
            var parent = Read(view, q);
            long cold = timer.ElapsedMilliseconds;
            timer.Restart();
            var a = Read(view, Page(s, fp, "scans", 2, 0, 1), parent);
            long child = timer.ElapsedMilliseconds;
            timer.Restart();
            var b = Read(view, Page(s, fp, "scans", 2, 1, 1), a);
            long warm = timer.ElapsedMilliseconds;
            decimal origin = -4611686018427387903m;
            Check(a.Summary.Frames == 20000000 && a.Summary.First == origin && a.Summary.End == origin+20000000 &&
                  a.Rows[0].Span.Stop == origin+1 && b.Rows[0].Span.First == origin+1 && b.Rows[0].Span.Stop == null);
            Console.WriteLine("max cancel/cold/child/next_ms {0} {1} {2} {3}", cancel, cold, child, warm);
        }
        using (var next = new CoreClient(work))
        using (var view = new CameraBrowser(next))
        {
            var pending = view.LoadAsync(Page(next.Query(), fp));
            Thread.Sleep(600);
            Check(!pending.IsCompleted);
            view.Dispose();
            Reject<OperationCanceledException>(() => pending.GetAwaiter().GetResult());
        }
        using (var reopened = new CoreClient(work)) Check(!reopened.Query().ReadOnly);
        Console.WriteLine("closed");
    }

    public static int Main(string[] args)
    {
        try { return Run(args); }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.GetType().Name + " " + ex.StackTrace);
            return 1;
        }
    }

    static int Run(string[] args)
    {
        switch (args[0])
        {
            case "offline": Offline(args[1],args[2],args[3]); break;
            case "advance": Advance(args[1],args[2],args[3]); break;
            case "max": LongRun(args[1],args[2]); break;
            default:
                using (var core = new CoreClient(args[1]))
                using (var view = new CameraBrowser(core))
                {
                    var s = core.Query();
                    var p = Read(view, Page(s, args[2]));
                    if (args[0] == "broken")
                        Check(p.Error == "UNAVAILABLE" && Read(view, Page(s, args[3])).Total == 2);
                    else Check(p.Availability == args[0] && p.Rows.Count == 0 && p.Summary == null);
                    Console.WriteLine(args[0]);
                }
                break;
        }
        return 0;
    }
}
