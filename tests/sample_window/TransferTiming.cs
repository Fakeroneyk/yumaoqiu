using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using Microsoft.Web.WebView2.Core;

// Compiled only into the isolated transfer test. Page timestamps share one
// performance time origin and are never subtracted from host stopwatch values.
internal static partial class PlaybackWindow
{
    static readonly Dictionary<string,string> frameCommands = new Dictionary<string,string>();
    static int[] previousTiming;

    const string TimingObserver = @"
        if(q.readTiming || v || !enabled('sampleOpen'))return false;
        const slider=e('sampleSeek'), us=x=>Math.round(x*1000), now=()=>us(performance.now());
        let session=null, generation=0, bad=false;
        function begin(target){
            const action=session.action={target,at:now(),cleared:false};
            // The player clears the old label synchronously in the input handler.
            queueMicrotask(()=>{action.cleared=!p.textContent.trim()});
        }
        e('sampleOpen').addEventListener('click',()=>{
            if(session)bad=true;
            session={seq:0,serial:0};
            begin(0);
        },true);
        e('sampleClose').addEventListener('click',()=>{session=null},true);
        slider.addEventListener('input',()=>{
            if(!session?.action.used || session.node!==e('sampleVideo')){bad=true;return}
            begin(slider.valueAsNumber);
        },true);

        new MutationObserver(()=>{
            const node=e('sampleVideo'), owner=session;
            if(!node || !owner || owner.node===node)return;
            if(owner.node){bad=true;return}
            owner.node=node;
            function frame(stamp,meta){
                const entered=performance.now(), at=us(entered);
                if(owner!==session || !node.isConnected || node!==e('sampleVideo'))return;
                const a=owner.action, sent=us(meta.presentationTime), ticks=Math.round(meta.mediaTime*120000);
                if(sent>=a.at){
                    if(!a.frame){
                        a.frame={ticks,sent,at};
                        q.frameClock=[stamp,meta.presentationTime,entered];
                    }
                    if(a.frame.ticks!==ticks)bad=true;
                }
                node.requestVideoFrameCallback(frame);
            }
            node.requestVideoFrameCallback(frame);
        }).observe(e('sampleStage'),{childList:true});

        chrome.webview.addEventListener('message',({data:d})=>{
            const at=now();
            if(d.type!=='sample' || !session)return;
            if(d.state==='preparing'){
                if(session.seq || !Number.isSafeInteger(d.seq) || d.seq<=generation)bad=true;
                generation=session.seq=d.seq;
            }
            if(d.seq!==session.seq)return;
            if(d.state==='ready')session.ready=true;
            if(d.state!=='frame' || p.textContent.trim()!==d.pts ||
               p.dataset.stream!==String(d.stream) || p.dataset.ticks!==String(d.ticks))return;
            if(!session.ready || d.stream!==0 || !Number.isSafeInteger(d.serial) ||
               d.serial<=session.serial || !Number.isSafeInteger(d.ticks))bad=true;
            session.serial=d.serial;
            const a=session.action;
            if(!a.reply)a.reply={serial:d.serial,ticks:d.ticks,pts:d.pts,at};
            if(a.reply.ticks!==d.ticks || a.reply.pts!==d.pts)bad=true;
        });

        q.visiblePosition=before=>{
            const at=now(), node=e('sampleVideo'), a=session?.action;
            if(!a || !node || node!==session.node || !node.isConnected ||
               !session.seq || q.generation!==session.seq)return [];
            if(before && q.current!==node){
                q.current=node;
                node.scrollIntoView({block:'center'});
            }
            if(node!==q.current || node.error || node.readyState<2 || !node.paused || node.seeking ||
               node.videoWidth!==960 || node.videoHeight!==540 || !node.getClientRects().length ||
               slider.valueAsNumber!==a.target)return [];
            const r=node.getBoundingClientRect(), pos=Math.round(node.currentTime*120000);
            if(pos!==Math.min(1199999,a.target) || r.width<128 || r.height<72 ||
               r.left<0 || r.top<0 || r.right>innerWidth || r.bottom>innerHeight)return [];
            return [innerWidth,innerHeight,Math.round(r.left),Math.round(r.top),Math.round(r.width),
                    Math.round(r.height),session.seq,a.target,pos,a.at,before?now():at];
        };

        q.readTiming=()=>{
            const a=session?.action, node=e('sampleVideo');
            if(bad || !a?.cleared || a.used || !a.frame || !a.reply ||
               !node || node!==session.node || node!==q.current || !node.paused || node.seeking ||
               !node.isConnected || !node.getClientRects().length || node.readyState<2 || node.error ||
               slider.valueAsNumber!==a.target || panel.dataset.state!=='ready' ||
               !session.seq || q.generation!==session.seq || !p.getClientRects().length ||
               a.frame.ticks!==a.reply.ticks || p.textContent.trim()!==a.reply.pts ||
               p.dataset.ticks!==String(a.reply.ticks) || p.dataset.stream!=='0')return [];
            a.used=true;
            const row=[session.seq,a.reply.serial,a.target,a.frame.ticks,Number(a.reply.pts),
                       a.at,a.frame.sent,a.frame.at,a.reply.at,now()];
            return row.every(Number.isSafeInteger)?row:[];
        };
        return true;";

    static async Task InstallTiming()
    {
        stage = "install-timing";
        view.CoreWebView2.WebMessageReceived += (sender, args) => {
            if (args.Source != Origin) return;
            string text;
            try { text = args.TryGetWebMessageAsString(); }
            catch (ArgumentException) { return; }
            if (text == null || !text.StartsWith("library.frame:", StringComparison.Ordinal)) return;
            string[] fields = text.Split(':');
            if (fields.Length != 4) { failedCode = -31; return; }
            string id = fields[1] + ":" + fields[2];
            if (frameCommands.ContainsKey(id)) { failedCode = -32; return; }
            frameCommands.Add(id, fields[3]);
        };
        Check(await Eval(TimingObserver) == "true");
    }

    // First matching compositor screenshot, independent of the frame label.
    // Sample the page clock again before decoding the screenshot in the host.
    static async Task<int[]> Visible(int index, int target)
    {
        stage = "visible-video";
        var timer = Stopwatch.StartNew();
        int timeout = index == 0 && target == 0 ? 32000 : 5000;
        int attempts = 0;
        while (timer.ElapsedMilliseconds < timeout)
        {
            Check(failedCode == 0);
            var before = Json.Deserialize<int[]>(await Eval("return q.visiblePosition(true)"));
            if (before == null || before.Length != 11)
            {
                await Task.Delay(8);
                continue;
            }
            Check(before[6] > 0 && before[7] == target && before[9] > 0 && before[9] <= before[10]);
            stage = "visible-pixels";
            using (var stream = new MemoryStream())
            {
                attempts++;
                await view.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, stream);
                var after = Json.Deserialize<int[]>(await Eval("return q.visiblePosition(false)"));
                if (after == null || after.Length != 11 || !before.Take(10).SequenceEqual(after.Take(10))) continue;
                Check(after[10] > before[10]);
                stream.Position = 0;
                using (var image = new Bitmap(stream))
                {
                    var errors = ReadPatches(image, before, calibration[0][index]);
                    if (errors[0] > 10 || errors[1] > 28) continue;
                    Check(timer.ElapsedMilliseconds < timeout);
                    return new[] { before[6], target, before[10], after[10], errors[0], errors[1], attempts };
                }
            }
        }
        throw new TimeoutException();
    }

    // Call only after Capture succeeds. The last timestamp includes the
    // independent pixel check. presentationTime measures compositor submission.
    static async Task<int[]> Timing(int index, int target, int expectedSequence)
    {
        stage = "timing-record";
        var row = Json.Deserialize<int[]>(await Eval("return q.readTiming()"));
        Check(row != null && row.Length == 10 && row[0] > 0 && row[1] > 0 && row[2] == target);
        stage = "timing-frame";
        int first = calibration[0][0][0], pts = calibration[0][index][0];
        int end = Math.Min(1200000, 2 * (calibration[0][index+1][0] - first));
        Check(row[3] == 2 * (pts - first) && row[4] == pts && row[3] <= target &&
              Math.Min(target, 1199999) < end && target <= 1200000);
        Check(lastRectangle[6] == row[0] && lastRectangle[7] == pts && lastRectangle[8] == 0 &&
              lastRectangle[9] == row[3] && lastRectangle[10] == 1);
        stage = "timing-command";
        string command = String.Format(CultureInfo.InvariantCulture, "{0}:{1}", row[0], row[1]);
        string ticks;
        Check(frameCommands.TryGetValue(command, out ticks) && ticks == row[3].ToString(CultureInfo.InvariantCulture));
        string issue = TimingIssue(row, index, target, expectedSequence);
        if (issue != null)
        {
            // Preserve the two complete observations even when Picture fails
            // before Finish publishes the trace. No page text or media here.
            stage = "timing-order-" + issue;
            Console.Error.WriteLine("timing-evidence " + Json.Serialize(new {
                issue, index, target, expectedSequence, current = row, previous = previousTiming
            }));
            try
            {
                var clock = Json.Deserialize<double[]>(await Eval("return q.frameClock"));
                if (clock != null && clock.Length == 3)
                    Console.Error.WriteLine("timing-clock-ms " + Json.Serialize(clock));
            }
            catch (Exception) { Console.Error.WriteLine("timing-clock-unavailable"); }
            throw new InvalidDataException();
        }
        previousTiming = row;
        return row;
    }

    static string TimingIssue(int[] row, int index, int target, int expectedSequence)
    {
        if (row[5] <= 0) return "action";
        if (row[5] > row[6]) return "submission";
        if (row[6] > row[7]) return "callback";
        if (row[6] > row[8]) return "reply";
        if (row[7] > row[9]) return "confirmed-callback";
        if (row[8] > row[9]) return "confirmed-reply";
        if (previousTiming == null || row[0] > previousTiming[0])
        {
            if (index != 0 || target != 0) return "first";
        }
        else
        {
            if (row[0] != previousTiming[0]) return "generation";
            if (row[1] <= previousTiming[1]) return "serial";
            if (row[3] == previousTiming[3]) return "frame";
        }
        if (previousTiming != null && row[5] < previousTiming[9]) return "overlap";
        if (row[0] != expectedSequence) return "sequence";
        return null;
    }
}
