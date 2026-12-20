using System;
using System.IO;

static class QualityReviewTests
{
    static readonly string Archive = new string('a',32), Fp = new string('b',64);
    static readonly HistoryClip Clip = new HistoryClip(0,9007199254740993L,9007199254741010L,-8,4);
    static readonly StatusReply Status = Snapshot(87);
    static int checks;

    static StatusReply Snapshot(long revision)
    {
        return new StatusReply { ArchiveId = Archive, Ok = true, Revision = revision, RecordingCount = 1 };
    }

    static void Check(bool ok)
    {
        if (!ok) throw new Exception("check " + checks);
        checks++;
    }

    static void Reject(Action task)
    {
        try { task(); }
        catch (InvalidDataException) { checks++; return; }
        throw new Exception("accepted " + checks);
    }

    static void Messages()
    {
        string start = "quality.preview:36:32:31:17:";
        string text = start + "keep,unknown,adjust,good:1";
        var input = QualityAction.Parse(text);
        Check(input.Kind == "preview" && input.Sequence == 36 && input.Generation == 17 &&
            input.Sample == 32 && input.Parent == 31 && input.Motion && input.Answers[1] == "unknown");
        Check(input.PageMatches("\"" + text + "\""));
        foreach (var other in new[] { null, "true", text, "\""+text+" \"", "\""+text.Replace(":17:",":18:")+"\"" })
            Check(!input.PageMatches(other));
        foreach (var bad in new[] { text + "\n",text + ":1",text + '\0',text + Fp,text.Replace("17","0"),
            text.Replace("32:31","31:31"),text.Replace("32","30"),text.Replace("36","036"),
            text.Replace("36","-1"),text.Replace("36","2147483648"),text.Replace("36","３６"),
            text.Replace("36","0"),text.Replace("36","36 "),text.Replace("good","GOOD"),
            text.Replace("good","good,good"),text.Replace("good",""),text.Replace("17","17.0"),
            start+"good,adjust,keep,adjust:0", start+"keep,keep,keep,keep:0",start+"adjust,keep,keep,unknown:1",
            "quality.commit:1","quality.cancel:1:0","quality.restore:1:0:0","quality.restore:1:1:20",
            "quality.restore:1:1:01","quality.restore:1:1:-1","quality.restore:1:1:0:"+Fp,
            "quality.lookup:1:"+Archive, "quality.lookup:1\n","quality.received:0",null,"",new string('a',512) })
            Check(QualityAction.Parse(bad) == null);
        foreach (var op in new[] { "lookup","cancel","received","conflict" })
        {
            var request = QualityAction.Parse("quality."+op+":2147483647");
            Check(request.Sequence == Int32.MaxValue && request.Kind == op);
        }
        Check(QualityAction.Parse("quality.restore:1:2:19").Index == 19);
        Check(QualityAction.Parse("quality.restore:1:2:0").Parent == 2);
        string[] all = { "keep","unknown","adjust","good" };
        foreach (var a in all) foreach (var b in all) foreach (var c in all) foreach (var d in all)
        for (int motion = 0; motion <= 1; ++motion)
        {
            var choices = new[] { a,b,c,d };
            var cmd = QualityAction.Parse(start+String.Join(",",choices)+":"+motion);
            bool valid = Array.Exists(choices,v => v != "keep") && (motion == 1) == (d == "good" || d == "adjust");
            Check(valid == (cmd != null));
            if (valid) Check(String.Join(",",cmd.Answers) == String.Join(",",choices));
        }
    }

    static HistoryPage Page(int offset, Action<HistoryRow> change)
    {
        var p = new HistoryPage { Total = 86, Supported = true };
        for (long n = 87-offset; n >= 2 && p.Rows.Count < 20; n--)
        {
            var row = new HistoryRow { Version = n, Previous = n == 2 ? 0 : n-1, Clip = Clip };
            for (int i = 0; i < 4; ++i) row.Answers[i] = "unknown";
            row.Answers[0] = n%2 == 0 ? "good" : "adjust";
            row.Origins[0] = n;
            if (change != null) change(row);
            p.Rows.Add(row);
        }
        new HistoryPage.Binding(p,Status,Fp,Clip,offset);
        return p;
    }

    static QualityOutcome Request(long n, long target, bool saved)
    {
        var values = target == 0 ? new[] { n%2 == 0 ? "good":"adjust","keep","unknown","keep" }
            : new[] { "good","unknown","unknown","unknown" };
        var req = new QualityWrite(new string('c',32),Snapshot(n-1),Fp,Clip,n-1,values,
            target == 0 ? new string('d',32) : null,target);
        return new QualityOutcome(req, new QualityReceipt { State = saved ? "saved":"absent",
            Revision = saved ? n : 87, Recordings = 1 });
    }

    static void Versions()
    {
        for (int n = 4; n <= 87; ++n)
        {
            var saved = Request(n,0,true);
            var proof = QualityProof.Read(saved,Status,i=>Page(i,null));
            Check(proof.Current == 87 && proof.Target == null);
        }
        var pending = Request(87,4,false);
        var target = QualityProof.Read(pending,Status,i=>Page(i,null));
        Check(target.Target.Version == 4 && target.Current == 87 && target.Target.BelongsTo(Status,Fp));
        Check(QualityProof.Read(Request(85,0,false),Status,i=>Page(i,null)).Target == null);
        var earlier = Request(44,0,true);
        foreach (var change in new Action<HistoryRow>[] {
            r=>r.Previous--, r=>r.Answers[0]="adjust", r=>r.Origins[0]=42,
            r=>r.Clip=new HistoryClip(0,Clip.StartTicks+1,Clip.StopTicks,-8,4),
            r=>r.Version--, r=>r.Restore=4, r=>r.Answers[2]="adjust"
        })
            Reject(()=>QualityProof.Read(earlier,Status,i=>Page(i,r=>{ if(r.Version==44) change(r); })));
        Reject(()=>QualityProof.Read(pending,Status,i=>Page(i,r=>{ if(r.Version==4) r.Answers[0]="adjust"; })));
        Reject(()=>QualityProof.Read(earlier,Status,i=>Page(0,null)));
        Reject(()=>QualityProof.Read(earlier,Status,i=>new HistoryPage{Supported=true}));
        Reject(()=>QualityProof.Read(earlier,Snapshot(43),i=>Page(i,null)));
        Reject(()=>QualityProof.Read(earlier,Status,i=>{var p=Page(i,null);if(i!=0)p.Total--;return p;}));
        Reject(()=>QualityProof.Read(earlier,Status,i=>{var p=Page(i,null);p.Rows[0].Answers[1]="adjust";return p;}));
        Reject(()=>QualityProof.Read(earlier,Status,i=>new HistoryPage{Hint="stale"}));
        var bottom = Request(4,0,true);
        Reject(()=>QualityProof.Read(bottom,Status,i=>Page(i,r=>{
            if (i == 40) r.Answers[0] = r.Answers[0] == "good" ? "adjust" : "good";
        })));
        int reads = 0;
        QualityProof.Read(earlier,Status,i=>{ if (i==40) reads++; return Page(i,null); });
        Check(reads == 1);
        var absent = Request(4,0,false);
        Reject(()=>QualityProof.Read(absent,Status,i=>{
            var p = Page(i,r=>{
                if (r.Version == 4) r.Previous = 2;
                if (r.Version == 2) r.Answers[0]="adjust";
            });
            p.Rows.RemoveAll(row=>row.Version == 3);
            p.Total--;
            var copy = new HistoryPage { Supported=true, Total=p.Total };
            foreach (var row in p.Rows)
            {
                var candidate = new HistoryRow { Version=row.Version,Previous=row.Previous,Clip=Clip };
                row.Answers.CopyTo(candidate.Answers,0);
                row.Origins.CopyTo(candidate.Origins,0);
                copy.Rows.Add(candidate);
            }
            new HistoryPage.Binding(copy,Status,Fp,Clip,i);
            return copy;
        }));
    }

    // Hidden revisions from several recoveries compete for the same 20
    // places, even when each of the visible pages is individually plausible.
    static void Gap()
    {
        var snapshot = Snapshot(1000);
        var write = new QualityWrite(new string('c',32),Snapshot(675),Fp,Clip,673,
            new[]{"good","keep","keep","keep"},new string('d',32),0);
        var item = new QualityOutcome(write,new QualityReceipt{State="saved",Revision=676,Recordings=1});
        for (int refs = 0; refs <= 20; refs++)
        {
            Func<int,HistoryPage> page = offset => {
                var p = new HistoryPage { Supported=true,Total=261 };
                for (int i=offset; i<261 && i<offset+20; i++)
                {
                    long rev = 1000-3*i;
                    var row = new HistoryRow { Clip=Clip,Version=rev,Previous=i==260?0:rev-3 };
                    row.Answers[0] = i%2==0?"good":"adjust";
                    for(int n=1; n<4; n++) row.Answers[n]="unknown";
                    if (i<refs) row.Restore = 705+2*i;
                    row.Origins[0] = row.Restore==0?rev:row.Restore-1;
                    p.Rows.Add(row);
                }
                new HistoryPage.Binding(p,snapshot,Fp,Clip,offset);
                return p;
            };
            if (2*refs+1 > 20) Reject(()=>QualityProof.Read(item,snapshot,page));
            else Check(QualityProof.Read(item,snapshot,page).Current==1000);
        }
    }

    static void Main()
    {
        Gap();
        Messages();
        Versions();
        Console.WriteLine("checks=" + checks);
    }
}
