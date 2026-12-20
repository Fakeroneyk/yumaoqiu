using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

static class QualitySessionTests
{
    static readonly string Archive = new string('a',32), Fp = new string('b',64), Op = new string('c',32);
    static readonly string Other = new string('d',32), Token = new string('e',32);
    static readonly string[] Choices = { "good","keep","adjust","keep" };
    static int checks;

    static void Check(bool ok)
    {
        if (!ok) throw new Exception("check " + (checks + 1));
        checks++;
    }

    static void Reject(Action action)
    {
        try { action(); }
        catch (InvalidOperationException) { checks++; return; }
        catch (InvalidDataException) { checks++; return; }
        catch (IOException) { checks++; return; }
        catch (OperationCanceledException) { checks++; return; }
        throw new Exception("accepted " + (checks + 1));
    }

    static StatusReply Snapshot(long rev = 5, bool read = false)
    {
        return new StatusReply { ArchiveId = Archive, RecordingCount = 1, Revision = rev, Ok = true, ReadOnly = read };
    }

    static Stream Bytes(string text)
    {
        return new MemoryStream(Encoding.ASCII.GetBytes(text + "\n"));
    }

    sealed class Case
    {
        internal readonly string Work = Path.GetFullPath(Guid.NewGuid().ToString("N"));
        internal StatusReply Current = Snapshot();
        internal readonly SampleReply Ready, Frame, Closed;
        internal readonly QualityPending Disk;
        internal long Now;
        internal int History, Saves, Lookups;
        internal bool WithHistory, Unsupported, Absent, Lose, Fail, Stale;
        internal QualityWrite Last;
        internal Action DuringRead, DuringSend;
        internal Case()
        {
            Directory.CreateDirectory(Work);
            Disk = new QualityPending(Work,Archive,false);
            Ready = new SampleReply(SampleRequest.Poll(Other,Current,Op,Fp),80,3,0,9007199254740993L,9007199254741003L,-10);
            Frame = new SampleReply(SampleRequest.Frame(Other,Current,Ready,0),-10);
            Closed = new SampleReply(SampleRequest.Close(Other,Current,Op),"closed");
        }
        internal HistoryClip Clip { get { return new HistoryClip(0,Ready.StartTicks,Ready.StopTicks,-10,3); } }
        internal HistoryPage Page(StatusReply status, string fp, HistoryClip clip, int offset)
        {
            Check(fp == Fp && clip.Same(Clip) && offset == 0 && status.Revision == 5);
            History++;
            if (DuringRead != null) DuringRead();
            if (Stale) return new HistoryPage { Hint = "stale" };
            if (!WithHistory) return new HistoryPage { Supported = !Unsupported };
            return TargetPage(status,fp,clip);
        }

        internal HistoryPage TargetPage(StatusReply status,string fp, HistoryClip filter = null)
        {
            var page = new HistoryPage { Supported = true, Total = 2 };
            foreach (long n in new long[] { 4,2 })
            {
                var row = new HistoryRow { Version = n, Previous = n == 4 ? 2 : 0, Clip = Clip };
                for (int i = 0; i < 4; i++) row.Answers[i] = "unknown";
                row.Answers[0] = n == 4 ? "adjust" : "good";
                row.Answers[1] = "adjust";
                row.Origins[0] = n;
                row.Origins[1] = 2;
                page.Rows.Add(row);
            }
            string wire = "{\"id\":\""+Token+"\",\"ok\":true,\"rev\":"+status.Revision+
                ",\"result\":{\"fingerprint\":\""+fp+"\",\"offset\":0,\"total\":2,\"supported\":true,\"rows\":"+page.RowsJson()+"}}";
            return DesktopProtocol.ReadHistory(Bytes(wire),Token,status,fp,filter,0);
        }

        internal QualityReceipt Send(QualityWrite w,bool lookup,StatusReply status)
        {
            if (lookup) Lookups++; else Saves++;
            Last = w;
            Check(Disk.Read().SequenceEqual(w.Request(false)));
            if (DuringSend != null) DuringSend();
            if (Lose) throw new IOException();
            string head = "{\"id\":\""+w.Id+"\",";
            string fields = "\"fingerprint\":\""+w.Fingerprint+"\"";
            string body = Fail ? "\"ok\":false,\"error\":\"BUSY\",\"hint\":\"busy\",\"retry\":true}" :
                Absent ? "\"ok\":true,\"rev\":"+status.Revision+",\"result\":{\"state\":\"absent\","+fields+"}}" :
                "\"ok\":true,\"rev\":6,\"result\":{\"state\":\"saved\",\"recordings\":1,\"version\":6,"+fields+"}}";
            var receipt = w.Read(Bytes(head+body),lookup,status);
            if (!lookup && !Fail) Current.Revision=6;
            return receipt;
        }

        internal QualitySession Start()
        {
            return new QualitySession(Work,Current,() => Current,Page,Send,() => Now);
        }
        internal QualitySession Begin()
        {
            var flow = Start();
            flow.Begin(Ready,Frame,Choices,false);
            return flow;
        }
    }

    static void Guard()
    {
        var c = new Case();
        Reject(() => c.Start().AfterClose(c.Closed));
        Reject(() => c.Start().Commit(null));
        Reject(() => c.Start().Begin(c.Ready,null,Choices,false));
        Reject(() => c.Start().Begin(c.Ready,c.Frame,new[]{"good","keep","keep","good"},false));
        Reject(() => c.Start().Begin(c.Ready,c.Frame,Choices,true));
        Reject(() => c.Start().Begin(c.Ready,c.Frame,new[]{"keep","keep","keep","keep"},false));
        Reject(() => c.Start().Begin(c.Ready,c.Frame,new[]{"good","keep","x","keep"},false));
        var foreign = new SampleReply(SampleRequest.Poll(Op,c.Current,Other,Fp),80,3,0,0,10,-10);
        Reject(() => c.Start().Begin(foreign,c.Frame,Choices,false));
        Reject(() => c.Start().Begin(c.Ready,new SampleReply(SampleRequest.Frame(Other,c.Current,c.Ready,2),-9),Choices,false));
        var one = new SampleReply(SampleRequest.Poll(Other,c.Current,Op,Fp),80,1,0,0,1,0);
        Reject(() => c.Start().Begin(one,new SampleReply(SampleRequest.Frame(Other,c.Current,one,0),0),
            new[]{"good","keep","keep","adjust"},true));
        var flow = c.Begin();
        Reject(() => flow.Begin(c.Ready,c.Frame,Choices,false));
        flow.Cancel();
        Reject(() => flow.AfterClose(c.Closed));
        Reject(() => c.Begin().AfterClose(new SampleReply(SampleRequest.Close(Other,c.Current,Op),"closing")));
        Reject(() => c.Begin().AfterClose(new SampleReply(SampleRequest.Close(Op,c.Current,Other),"closed")));
        Reject(() => c.Begin().AfterClose(new SampleReply("DENIED","expired",false)));
        Check(c.History==0 && c.Saves==0 && c.Disk.Read()==null);
        c.Current.ReadOnly=true;
        Reject(() => c.Begin());
        Reject(() => c.Start().Restore(Fp,c.TargetPage(c.Current,Fp).Rows[1]));
        Check(c.Start().Lookup().State=="none" && c.Lookups==0);
        Console.WriteLine("gates");
    }

    static void Compare()
    {
        var c = new Case { WithHistory=true };
        var s = c.Start();
        var answers = new[]{"unknown","keep","good","adjust"};
        s.Begin(c.Ready,c.Frame,answers,true);
        answers[0]="good";
        Check(c.History==0);
        var diff = s.AfterClose(c.Closed);
        Check(c.History==1 && diff.Version==4 && diff.Restore==0 && diff.Changed);
        Check(diff.Before.SequenceEqual(new[]{"adjust","adjust","unknown","unknown"}));
        Check(diff.After.SequenceEqual(new[]{"unknown","adjust","good","adjust"}));
        Check(diff.Origins.SequenceEqual(new long[]{4,2,0,0}));
        Check(diff.Choices.SequenceEqual(new[]{"unknown","keep","good","adjust"}));
        diff.After[0]="bad"; diff.Choices[1]="bad"; diff.Origins[0]=0;
        Check(c.Saves==0 && c.Disk.Read()==null);
        var other = c.Begin();
        var foreign = other.AfterClose(c.Closed);
        Reject(() => other.Commit(diff));
        Reject(() => c.Start().Commit(foreign));
        Check(c.Saves==0);
        var done = s.Commit(diff);
        Check(done.State=="saved" && done.Revision==6 && c.Saves==1 && c.Last.Observed);
        Check(c.Last.Answers.SequenceEqual(new[]{"unknown","keep","good","adjust"}));
        Reject(() => s.Commit(diff));
        Reject(() => c.Start().Acknowledge(done));
        Check(c.Disk.Read()!=null);
        s.Acknowledge(done);
        Reject(() => s.Acknowledge(done));
        Check(c.Disk.Read()==null);
        Console.WriteLine("comparison");
    }

    static void History()
    {
        var c = new Case { WithHistory=true };
        var current = c.TargetPage(c.Current,Fp);
        Reject(() => c.Start().Restore(Fp,current.Rows[0]));
        var stale = c.TargetPage(Snapshot(6),Fp).Rows[1];
        Reject(() => c.Start().Restore(Fp,stale));
        var wrong = c.TargetPage(c.Current,new string('f',64)).Rows[1];
        Reject(() => c.Start().Restore(Fp,wrong));
        var tampered = c.TargetPage(c.Current,Fp).Rows[1];
        tampered.Answers[1]="good";
        Reject(() => c.Start().Restore(Fp,tampered));
        var unchanged = c.Start();
        unchanged.Begin(c.Ready,c.Frame,new[]{"adjust","keep","keep","keep"},false);
        var no = unchanged.AfterClose(c.Closed);
        Check(!no.Changed);
        Reject(() => unchanged.Commit(no));
        Check(c.Disk.Read()==null && c.Saves==0);
        var s = c.Start();
        var diff = s.Restore(Fp,current.Rows[1]);
        current.Rows[1].Answers[0]="adjust";
        Check(diff.Changed && diff.Version==4 && diff.Restore==2 && diff.After[0]=="good");
        Check(diff.RestoredOrigins.SequenceEqual(new long[]{2,2,0,0}));
        var done = s.Commit(diff);
        Check(c.Last.Sample==null && !c.Last.Observed && c.Last.Restore==2 && c.Last.Answers[0]=="good");
        s.Acknowledge(done);
        Check(c.Saves==1 && c.Disk.Read()==null);
        Console.WriteLine("restore");
    }

    static void Cancelled()
    {
        var c = new Case();
        c.Unsupported=true;
        Reject(() => c.Begin().AfterClose(c.Closed));
        c.Unsupported=false; c.Stale=true;
        Reject(() => c.Begin().AfterClose(c.Closed));
        c.Stale=false;
        var s=c.Begin();
        c.DuringRead=s.Cancel;
        Reject(() => s.AfterClose(c.Closed));
        c.DuringRead=null;
        s=c.Begin();
        var diff=s.AfterClose(c.Closed);
        s.Cancel();
        Reject(() => s.Commit(diff));
        s=c.Begin();diff=s.AfterClose(c.Closed);
        c.Now=120000;
        Reject(() => s.Commit(diff));
        s=c.Begin();diff=s.AfterClose(c.Closed);
        c.Current.Revision++;
        Reject(() => s.Commit(diff));
        c.Current=Snapshot();
        s=c.Begin();diff=s.AfterClose(c.Closed);
        c.Current.ArchiveId=Other;
        Reject(() => s.Commit(diff));
        Check(c.Saves==0 && c.Disk.Read()==null);
        Console.WriteLine("cancel");
    }

    static void CancelBeforeSend()
    {
        var c = new Case();
        using (var entered = new ManualResetEventSlim())
        using (var resume = new ManualResetEventSlim())
        {
            var s = new QualitySession(c.Work,c.Current,() => {
                entered.Set();
                if (!resume.Wait(5000)) throw new TimeoutException();
                return c.Current;
            },c.Page,c.Send,() => c.Now);
            s.Begin(c.Ready,c.Frame,Choices,false);
            var comparison = s.AfterClose(c.Closed);
            var writing = Task.Run(() => s.Commit(comparison));
            Check(entered.Wait(5000));
            try { Check(s.CancelBeforeSend()); }
            finally { resume.Set(); }
            Reject(() => writing.GetAwaiter().GetResult());
            Check(c.Saves == 0 && c.Disk.Read() == null);
        }
        var sending = c.Begin();
        c.DuringSend = () => Check(!sending.CancelBeforeSend());
        var result = sending.Commit(sending.AfterClose(c.Closed));
        Check(c.Saves == 1 && result.State == "saved" && c.Disk.Read() != null);
        Check(!sending.CancelBeforeSend());
        sending.Acknowledge(result);
        Check(c.Disk.Read() == null);
        Console.WriteLine("before-send");
    }

    static void RefreshBounds()
    {
        foreach (bool before in new[]{true,false})
        {
            var c = new Case { Lose = true };
            var s = c.Begin();
            Reject(() => s.Commit(s.AfterClose(c.Closed)));
            c.Lose = false;
            c.Current.Revision = 100;
            s = c.Start();
            var seen = s.Lookup();
            Check(seen.Revision == 6);
            c.Current.Revision = before ? 96 : 110;
            if (before) Reject(() => s.Refresh(seen));
            else
            {
                Check(s.Refresh(seen).Revision == 110);
                c.Current.Revision = 105;
                Reject(() => s.Acknowledge(seen));
            }
            Check(c.Disk.Read() != null);
        }
        Console.WriteLine("refresh-bounds");
    }

    static void Durable()
    {
        var c = new Case { Lose=true };
        var s = c.Begin();
        var diff=s.AfterClose(c.Closed);
        Check(diff.Version==0 && diff.After[1]=="unknown");
        Reject(() => s.Commit(diff));
        var bytes = c.Disk.Read();
        Check(c.Saves==1 && bytes!=null);
        Reject(() => s.Commit(diff));
        Reject(() => { var next=c.Begin(); next.Commit(next.AfterClose(c.Closed)); });
        Check(c.Saves==1 && c.Disk.Read().SequenceEqual(bytes));
        c.Lose=false;
        c.Absent=true;
        c.Current.ReadOnly=true;
        var reader=c.Start();
        var unresolved=reader.Lookup();
        Check(unresolved.State=="absent" && unresolved.Choices.SequenceEqual(Choices));
        Reject(() => reader.Acknowledge(unresolved));
        c.Current=Snapshot(9);
        c.Current.RecordingCount=2;
        c.Absent=false;
        var writer=c.Start();
        var resolved=writer.Lookup();
        Check(resolved.State=="saved" && resolved.Revision==6 && c.Current.Revision==9);
        Check(c.Last.Request(false).SequenceEqual(bytes) && c.Saves==1 && c.Lookups==2);
        writer.Acknowledge(resolved);
        Check(c.Disk.Read()==null);
        Console.WriteLine("restart");
    }

    static void Unconfirmed()
    {
        var c=new Case { Fail=true };
        var s=c.Begin();
        var done=s.Commit(s.AfterClose(c.Closed));
        Check(done.State=="failed" && done.Hint=="busy" && c.Disk.Read()!=null);
        Reject(() => s.Acknowledge(done));
        var blocked=c.Start();
        var result=blocked.Lookup();
        Reject(() => blocked.Acknowledge(result));
        c.Fail=false; c.Absent=true;
        var fresh=c.Start();
        var missing=fresh.Lookup();
        Check(missing.State=="absent" && missing.Fingerprint==Fp && missing.Clip.Same(c.Clip));
        Check(missing.Choices.SequenceEqual(Choices) && missing.Restore==0 && missing.Version==0);
        fresh.Acknowledge(missing);
        Check(c.Disk.Read()==null && c.Saves==1);
        Console.WriteLine("absent");
    }

    static void InFlight()
    {
        var c=new Case();
        var s=c.Begin();
        var diff=s.AfterClose(c.Closed);
        using(var entered=new ManualResetEventSlim())
        using(var release=new ManualResetEventSlim())
        {
            c.DuringSend=delegate { entered.Set(); Check(release.Wait(8000)); };
            var task=Task.Run(() => s.Commit(diff));
            Check(entered.Wait(8000));
            try
            {
                Reject(() => s.Commit(diff));
                Reject(() => s.Lookup());
                s.Cancel();
                Check(c.Disk.Read()!=null);
            }
            finally { release.Set(); }
            Reject(() => task.GetAwaiter().GetResult());
        }
        c.Current=Snapshot(6);
        c.DuringSend=null;
        Check(c.Start().Lookup().State=="saved" && c.Saves==1 && c.Lookups==1);
        Console.WriteLine("late");
    }

    // Drive the production playback pump through a deterministic in-memory
    // transport. The packaged process test separately verifies real bytes.
    static void Handoff()
    {
        foreach (string mode in new[]{"ordinary","immediate","delayed","denied","abandon","inactive","late-frame"})
        {
            var c=new Case();
            bool closing=false, active=true;
            int closed=0, completed=0, broken=0, frame=0;
            using (var ready=new ManualResetEventSlim())
            using (var sent=new ManualResetEventSlim())
            using (var mapped=new ManualResetEventSlim())
            using (var release=new ManualResetEventSlim())
            using (var hold=new ManualResetEventSlim())
            using (var done=new ManualResetEventSlim())
            {
                Func<SampleRequest,SampleReply> pipe = q => {
                    switch (q.Command)
                    {
                        case "open": return new SampleReply(q,"running");
                        case "read": return new SampleReply(q,new byte[q.Count]);
                        case "frame": return new SampleReply(q,-10);
                        case "close":
                            closing = true;
                            if (mode=="denied") return new SampleReply("DENIED","denied",false);
                            if (mode!="immediate") return new SampleReply(q,"closing");
                            break;
                        case "poll":
                            if (!closing) return new SampleReply(q,80,3,0,c.Ready.StartTicks,c.Ready.StopTicks,-10);
                            release.Set();
                            if (!hold.Wait(5000)) throw new TimeoutException();
                            break;
                        default: throw new InvalidDataException();
                    }
                    Interlocked.Increment(ref closed);
                    return new SampleReply(q,"closed");
                };
                var p=new SamplePlayback(SampleAction.Parse("library.sample:10:9:0"),c.Current,Fp,0,
                    pipe,()=>1,()=>active,msg=>{
                        if (msg.Contains("\"ready\"")) ready.Set();
                        if (msg.Contains("\"frame\"")) { Interlocked.Increment(ref frame); mapped.Set(); }
                    },()=>{Interlocked.Increment(ref completed); done.Set();},
                    ()=>{Interlocked.Increment(ref broken); done.Set();});
                p.Start();
                Check(ready.Wait(5000));
                var s=c.Start();
                Reject(() => s.PrepareAsync(p,10,9,Choices,false).GetAwaiter().GetResult());
                SampleResource stream=null;
                p.Request(new string[0],(range,body)=>{stream=body;sent.Set();});
                Check(sent.Wait(5000) && stream.CanRead);
                Reject(() => s.PrepareAsync(p,10,9,Choices,false).GetAwaiter().GetResult());
                p.Frame(SampleAction.Parse("library.frame:10:1:0"));
                Check(mapped.Wait(5000) && frame==1);
                Reject(() => s.PrepareAsync(p,11,9,Choices,false).GetAwaiter().GetResult());
                Reject(() => s.PrepareAsync(p,10,8,Choices,false).GetAwaiter().GetResult());
                c.DuringRead=()=>Check(closed==1 && completed==1 && !stream.CanRead);
                if (mode=="ordinary")
                {
                    hold.Set();
                    p.Cancel(null);
                    Check(done.Wait(5000) && completed==1 && c.History==0);
                    continue;
                }
                var comparison=s.PrepareAsync(p,10,9,Choices,false);
                Check(!stream.CanRead && !p.Available);
                if (mode!="denied" && mode!="immediate")
                {
                    Check(release.Wait(5000) && c.History==0 && !comparison.IsCompleted);
                    p.Tick();
                    if (mode=="late-frame") p.Frame(SampleAction.Parse("library.frame:10:2:4"));
                    if (mode=="abandon") s.Cancel();
                    if (mode=="inactive") active=false;
                    hold.Set();
                }
                Check(done.Wait(5000));
                if (mode=="denied" || mode=="abandon" || mode=="inactive")
                {
                    Reject(() => comparison.GetAwaiter().GetResult());
                    Check(c.History==0 && (mode=="denied" ? broken==1 : completed==1));
                }
                else
                {
                    var result=comparison.GetAwaiter().GetResult();
                    Check(result.Changed && result.Version==0 && c.History==1);
                }
                Check(c.Saves==0 && c.Disk.Read()==null);
            }
        }
        Console.WriteLine("handoff");
    }

    static void ReceiptBoundary()
    {
        // A commit and a lookup both establish a minimum state for clearing.
        foreach (bool lookup in new[] {false,true})
        {
            foreach (bool absent in new[] {false,true})
            {
                if (!lookup && absent) continue;
                foreach (int kind in new[]{0,1,2})
                {
                    var c=new Case { Lose=lookup };
                    var s=c.Begin();
                    var diff=s.AfterClose(c.Closed);
                    QualityOutcome outcome;
                    if (lookup)
                    {
                        Reject(() => s.Commit(diff));
                        c.Lose=false; c.Absent=absent;
                        s=c.Start();
                        c.Current=Snapshot(9);
                        c.Current.RecordingCount=2;
                        outcome=s.Lookup();
                        c.Current=Snapshot(kind==0?8:9);
                        c.Current.RecordingCount=kind==0?2:kind==1?1:3;
                    }
                    else
                    {
                        outcome=s.Commit(diff);
                        c.Current=Snapshot(kind==0?5:kind==1?6:7);
                        c.Current.RecordingCount=kind+1;
                    }
                    var original=c.Disk.Read();
                    Reject(() => s.Acknowledge(outcome));
                    Check(c.Disk.Read().SequenceEqual(original) && c.Disk.Recordings==1);
                }
            }
        }
        Console.WriteLine("receipt-boundary");
    }

    static void Joined()
    {
        var c=new Case();
        var basis=Snapshot(23);
        var target=c.TargetPage(c.Current,Fp).Rows[1];
        var changed=Snapshot();
        changed.RecordingCount=2;
        var other=new QualitySession(c.Work,changed,null,c.Page,null,null);
        Reject(() => other.Restore(Fp,target));
        foreach (string mode in new[]{"legal","bad-value","bad-total","wrong-parent","extra","same","new-count"})
        {
            var original=new HistoryPage {Supported=true,Total=mode=="bad-total"?1:21};
            var first=new HistoryRow {Version=3,Clip=c.Clip};
            for(int i=0;i<4;i++) first.Answers[i]="unknown";
            first.Answers[0]=mode=="bad-value"?"adjust":"good";
            first.Origins[0]=3;
            original.Rows.Add(first);
            int off=mode=="bad-total"?0:20;
            original.Validate(23,null,off);
            new HistoryPage.Binding(original,basis,Fp,null,off);
            var exact=new HistoryPage {Supported=true,Total=mode=="extra"?22:21};
            for(long n=23;n>=4;n--)
            {
                var row=new HistoryRow { Version=n,Previous=n-1,Clip=c.Clip };
                for(int i=0;i<4;i++) row.Answers[i]="unknown";
                row.Answers[0]="good"; row.Origins[0]=3;
                row.Answers[1]=n%2==0?"good":"adjust"; row.Origins[1]=n;
                if (n==4 && mode=="same") {row.Answers[1]="unknown";row.Origins[1]=0;}
                if (mode=="wrong-parent")
                {
                    row.Origins[0]=0; row.Answers[0]="unknown";
                    if (n==4) row.Previous=2;
                }
                exact.Rows.Add(row);
            }
            exact.Validate(23,c.Clip,0);
            var source=Snapshot(23);
            if(mode=="new-count")source.RecordingCount=2;
            new HistoryPage.Binding(exact,source,Fp,c.Clip,0);
            var s=new QualitySession(c.Work,basis,null,(a,b,d,e)=>exact,null,null);
            if (mode=="legal") Check(s.Restore(Fp,first).Version==23);
            else Reject(()=>s.Restore(Fp,first));
        }
        Check(c.Disk.Read()==null);
        Console.WriteLine("joined");
    }

    static void RestoreTransfer()
    {
        foreach (string mode in new[] { "normal", "cancel", "stale", "foreign", "swapped", "other", "wrong-answer" })
        {
            var c = new Case { WithHistory = true, Absent = true };
            var shared = new object();
            var target = c.TargetPage(c.Current,Fp).Rows[1];
            var original = c.Start().Restore(Fp,target).Write;
            byte[] initial = original.Request(false);
            c.Disk.Publish(initial,1);
            var prior = new QualitySession(c.Work,c.Current,()=>c.Current,c.Page,c.Send,()=>0,shared);
            var seen = prior.Lookup();
            Check(seen.Restore == 2 && seen.State == "absent");
            c.Absent = false;
            QualitySession next = null;
            Func<StatusReply> fresh = delegate
            {
                if (mode == "cancel") Check(next.CancelBeforeSend());
                return mode == "stale" ? Snapshot(6) : c.Current;
            };
            next = new QualitySession(c.Work,c.Current,fresh,c.Page,c.Send,()=>0,
                mode == "foreign" ? new object() : shared);
            QualityComparison confirmed;
            if (mode == "other")
            {
                next.Begin(c.Ready,c.Frame,Choices,false);
                confirmed = next.AfterClose(c.Closed);
            }
            else confirmed = next.Restore(Fp,target);
            if (mode == "swapped")
            {
                c.Disk.Resolve(initial,1);
                c.Disk.Publish(initial,1);
            }
            if (mode == "wrong-answer") seen = new QualityOutcome();
            if (mode == "normal")
            {
                var done = next.CommitRestore(confirmed,prior,seen);
                Check(c.Saves == 1 && c.Lookups == 1 && done.State == "saved" && done.Restore == 2);
                Check(c.Last.Id != original.Id && c.Last.Id == confirmed.Write.Id);
                Reject(() => prior.Acknowledge(seen));
                Reject(() => next.CommitRestore(confirmed,prior,seen));
                next.Acknowledge(done);
                Check(c.Disk.Read() == null);
            }
            else
            {
                Reject(() => next.CommitRestore(confirmed,prior,seen));
                Check(c.Saves == 0 && c.Lookups == 1 && c.Disk.Read().SequenceEqual(initial));
            }
        }
        Console.WriteLine("restore-transfer");
    }

    static int Main()
    {
        try
        {
            if (Directory.GetCurrentDirectory().IndexOf(@"\.local\",StringComparison.OrdinalIgnoreCase)<0 ||
                Directory.GetFileSystemEntries(".").Length!=0) return 1;
            Guard(); Compare(); History(); Cancelled(); CancelBeforeSend(); RefreshBounds(); Durable(); Unconfirmed(); InFlight(); Handoff(); ReceiptBoundary(); Joined(); RestoreTransfer();
            Console.WriteLine("checks="+checks);
            return 0;
        }
        catch (Exception e)
        {
            Console.Error.WriteLine("failure after " + checks + " " + e.GetType().Name);
            foreach (var frame in new System.Diagnostics.StackTrace(e, false).GetFrames())
                Console.Error.WriteLine(frame.GetMethod().Name + " " + frame.GetILOffset());
            return 1;
        }
    }
}
