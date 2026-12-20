// Exercise the current signed-off StudioWindow and its actual private core.
// Keep screenshots, URLs and DOM observations in memory. Only report fixed labels and metrics.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal static partial class PlaybackWindow
{
    const BindingFlags Private = BindingFlags.NonPublic | BindingFlags.Instance;
    const string Origin = "https://studio.invalid/";
    const string Helpers = @"const e=id=>document.getElementById(id), v=e('sampleVideo'),
        panel=e('samplePanel'), p=e('samplePts'), q=window.__check;
        const enabled=id=>e(id)&&e(id).getClientRects().length&&!e(id).disabled;
        const pick=(file,button)=>[...document.querySelectorAll('#recordings li')]
          .find(row=>row.textContent.includes(file))?.querySelector(button);
        const fill=(id,val)=>{e(id).value=val;e(id).dispatchEvent(new Event('input',{bubbles:true}))};";
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    static readonly Stopwatch Clock = Stopwatch.StartNew();
    static readonly List<int> Responses = new List<int>();
    static readonly List<object> Requests = new List<object>();
    static readonly List<int[]> Residual = new List<int[]>();
    static readonly List<string> Cleared = new List<string>();
    static readonly List<string> Failures = new List<string>();
    static readonly List<object> Captures = new List<object>();
    static int[][][] calibration;
    static string stage = "startup";
    static Type window;
    static bool passed;
    static WebView2 view;
    static long start, firstResponse;
    static int failedCode;
    static long revisionMs;
    static int[] lastRectangle;
    static int[] lastReference;

    static void Check(bool valid)
    {
        if (!valid) throw new InvalidDataException();
    }

    static Task<string> Eval(string code)
    {
        return view.ExecuteScriptAsync("(()=>{" + Helpers + code + "})()");
    }

    static async Task Expect(string name, string test, int timeout = 18000)
    {
        stage = name;
        var elapsed = Stopwatch.StartNew();
        while (elapsed.ElapsedMilliseconds < timeout)
        {
            if (view.CoreWebView2 != null && view.CoreWebView2.Source == Origin)
            {
                if (await Eval("return Boolean(" + test + ")") == "true") return;
                if (failedCode != 0) throw new InvalidDataException();
            }
            await Task.Delay(45);
        }
        throw new TimeoutException();
    }

    static Task Click(string id)
    {
        return Expect(id, "enabled('" + id + "') && (e('" + id + "').click(),true)");
    }

    static async Task Observe()
    {
        // Correlate page and genuine host events without retaining the URL.
        await Expect("observer", @"((window.__check={generation:0,state:'',frame:null,ready:0,hint:''}),
           chrome.webview.addEventListener('message',({data:d})=>{
               if(d.type!=='sample')return;
               const r=window.__check;
               if(d.state==='preparing')r.preparing=performance.now();
               if(d.state==='ready'){
                   r.generation=d.seq;r.frame=null;r.ready=performance.now();
                   r.first=d.firstPts;r.start=d.startTicks;r.stop=d.stopTicks;r.frames=d.frames;
               }
               if(d.state==='frame'&&d.seq===r.generation){
                   r.frame=[d.pts,d.stream,d.ticks];r.frameAt=performance.now()
               }
               r.state=d.state;r.hint=d.hint||''
           }),true)");
        view.CoreWebView2.WebResourceRequested += (s,e) => {
            try
            {
                if (!e.Request.Uri.StartsWith(Origin + "sample/", StringComparison.Ordinal)) return;
                Requests.Add(new { source = (int)e.RequestedSourceKind, context = (int)e.ResourceContext,
                    range = e.Request.Headers.Contains("Range"), get = e.Request.Method == "GET" });
            }
            catch (Exception) { failedCode = -2; }
        };
        view.CoreWebView2.WebResourceResponseReceived += (s,e) => {
            try
            {
                string uri = e.Request.Uri;
                if (!uri.StartsWith(Origin + "sample/", StringComparison.Ordinal)) return;
                int code = e.Response.StatusCode;
                Responses.Add(code);
#if TRANSFER_TEST
                ObserveResponse(e);
                if (code == 403) return;
#endif
                if ((code != 200 && code != 206) || e.Request.Method != "GET" || !uri.StartsWith(Origin, StringComparison.Ordinal) ||
                    e.Response.Headers.GetHeader("Content-Type") != "video/mp4" ||
                    e.Response.Headers.GetHeader("Cache-Control") != "no-store")
                    failedCode = code;
                if (firstResponse == 0) firstResponse = Clock.ElapsedMilliseconds;
            }
            catch (Exception) { failedCode = -1; }
        };
    }

    static async Task Open(string file)
    {
        await Expect("inspect", "pick('" + file + "','.inspectButton') && !pick('" + file +
            "','.inspectButton').disabled && (pick('" + file + "','.inspectButton').click(),true)");
        await Expect("inspected", "e('sourceDialog').open && e('sourceName').textContent==='" + file +
            "' && enabled('sampleOpen') && e('inspectScope').textContent.includes('拍摄质量尚未检查')" +
            " && e('inspectFrames').textContent==='8' && !document.body.textContent.includes('private')");
    }

    static async Task Generate(string id, int from, int count)
    {
        int calls = Responses.Count;
        firstResponse = 0;
        start = Clock.ElapsedMilliseconds;
        await Expect("mark", "(q.mark=performance.now(),q.previous=q.generation,true)");
        await Click(id);
        int first = calibration[0][from][0] - calibration[0][0][0];
        await Expect("ready", "q.generation>q.previous && q.frames===" + count +
            " && +q.start===" + first + " && +q.stop===" + Math.Min(first + 600000, 702000) +
            " && q.first==='" + calibration[0][from][0] + "' && panel.dataset.state==='ready' && v && v.readyState>=2" +
            " && v.videoWidth===320 && v.videoHeight===180 && !v.error && e('sampleInterval').textContent" +
            " && (q.current=v,v.scrollIntoView({block:'center'}),true)", 32000);
        Check(firstResponse > start && failedCode == 0 && Responses.Count > calls);
    }

    // The rectangle and generation are sampled on both sides of CapturePreviewAsync.
    // Reject stale positions and superseded events, even for a plausible-looking screenshot.
    static async Task<int[]> ObserveFrame()
    {
        string raw = await Eval(@"if(!v||v.error||v.readyState<2||!p||!q.frame||!p.getClientRects().length||
             panel.dataset.state!=='ready'||!v.getClientRects().length||v.seeking)return [];
           const r=v.getBoundingClientRect(), pts=p.textContent.trim();
           if(!pts||v!==q.current||q.frame[0]!==pts||String(q.frame[1])!==p.dataset.stream||
             String(q.frame[2])!==p.dataset.ticks||r.width<128||r.height<72)return [];
           return [innerWidth,innerHeight,Math.round(r.left),Math.round(r.top),Math.round(r.width),
             Math.round(r.height),q.generation,Number(pts),q.frame[1],q.frame[2],v.paused?1:0,
             Math.round(q.ready-q.mark),Math.round(q.frameAt-q.mark),Math.round(q.preparing-q.mark)]");
        return Json.Deserialize<int[]>(raw);
    }

    static int[] ReadPatches(Bitmap bmp, int[] geometry, int[] expected)
    {
        double scale = Math.Min(geometry[4] / 320.0, geometry[5] / 180.0);
        double left = geometry[2] + (geometry[4] - 320 * scale) / 2;
        double top = geometry[3] + (geometry[5] - 180 * scale) / 2;
        int[] x = { 160, 32, 288, 32, 288 }, y = { 90, 18, 18, 162, 162 };
        // Maximum pixel error, then the count still matching in each of the five patches.
        int[] errors = new int[7];
        for (int i = 0; i < 5; i++)
        {
            int cx = (int)Math.Round((left + x[i] * scale) * bmp.Width / geometry[0]);
            int cy = (int)Math.Round((top + y[i] * scale) * bmp.Height / geometry[1]);
            Check(cx >= 3 && cy >= 3 && cx + 3 < bmp.Width && cy + 3 < bmp.Height);
            for (int dx = -3; dx <= 3; dx += 3)
                for (int dy = -3; dy <= 3; dy += 3)
                {
                    Color c = bmp.GetPixel(cx+dx, cy+dy);
                    Check(c.A == 255);
                    int k = 1 + i*3, type = i == 0 ? 0 : 1;
                    int error = Math.Max(Math.Abs(c.R-expected[k]),
                        Math.Max(Math.Abs(c.G-expected[k+1]), Math.Abs(c.B-expected[k+2])));
                    errors[type] = Math.Max(errors[type], error);
                    if (error <= (i == 0 ? 10 : 28)) errors[2+i]++;
                }
        }
        return errors;
    }

    static bool ClearedPatches(int[] errors)
    {
        return errors[2] < 9 && errors.Skip(3).All(count => count <= 1);
    }

    static bool InFrame(int startPts, int stopPts, int framePts, int ticks)
    {
        // This synthetic source uses exactly representable frame starts.
        return ticks >= 0 && ticks < 2 * (stopPts - startPts) && ticks == 2 * (framePts - startPts);
    }

    static async Task Capture(string label, int clip, int index, int from, bool paused)
    {
        stage = label;
        var watch = Stopwatch.StartNew();
        long since = Clock.ElapsedMilliseconds;
        var expected = calibration[clip][index];
        int[] errors = null;
        while (watch.ElapsedMilliseconds < 5000)
        {
            await Task.Delay(32);
            int[] before = await ObserveFrame();
            if (before.Length != 14 || before[7] != expected[0] || before[10] != (paused ? 1 : 0)) continue;
            int first = calibration[clip][from][0];
            int stop = Math.Min(first + 600000, calibration[clip][7][0] + 30000);
            Check(before[8] == 0 && InFrame(first, stop, expected[0], before[9]));
            using (var stream = new MemoryStream())
            {
                await view.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, stream);
                if (!before.Take(11).SequenceEqual((await ObserveFrame()).Take(11))) continue;
                stream.Position = 0;
                using (var image = new Bitmap(stream))
                {
                    errors = ReadPatches(image, before, expected);
#if QUALITY_TEST
                    if (errors[0] <= 10 && errors[1] <= 28) CheckCourt(image, before, expected);
#endif
                }
            }
            if (errors[0] > 10 || errors[1] > 28) continue;
            lastRectangle = before;
            lastReference = expected;
            Captures.Add(new {
                @case = label, clip, index, pts = before[7], stream = before[8], ticks = before[9],
                centerError = errors[0], markerError = errors[1], paused,
                preparingMs = before[13], readyMs = before[11], responseMs = firstResponse - start,
                frameNoticeMs = before[12], confirmedMs = Clock.ElapsedMilliseconds - start,
                sampleMs = Clock.ElapsedMilliseconds - since
            });
            return;
        }
        if (errors != null) Console.Error.WriteLine("pixel-error " + errors[0] + " " + errors[1]);
        throw new TimeoutException();
    }

    static async Task Seek(int ticks)
    {
        await Expect("seek-input", "enabled('sampleSeek') && (fill('sampleSeek','" + ticks + "')," +
            "e('sampleSeek').dispatchEvent(new Event('change',{bubbles:true})),true)");
    }

    static async Task CloseSample()
    {
        await Click("sampleClose");
        await Expect("closed", "panel.dataset.state==='idle' && enabled('sampleOpen')");
        await CheckCleared("closed");
    }

    static async Task CheckCleared(string why)
    {
        await Expect("unloaded", "!v && !p.textContent.trim() && !q.current.isConnected && q.current.paused" +
            " && !q.current.hasAttribute('src') && !q.current.currentSrc && !q.current.srcObject" +
            " && q.current.readyState===0 && !q.current.videoWidth && !q.current.videoHeight && !q.current.buffered.length");
        // A cleared DOM alone is insufficient if the compositor still shows an old frame.
        var elapsed = Stopwatch.StartNew();
        while (elapsed.ElapsedMilliseconds < 3000)
        {
            await Task.Delay(90);
            using (var stream = new MemoryStream())
            {
                await view.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, stream);
                stream.Position = 0;
                using (var image = new Bitmap(stream))
                {
                    var errors = ReadPatches(image, lastRectangle, lastReference);
                    if (ClearedPatches(errors))
                    {
                        Residual.Add(errors.Skip(2).ToArray());
                        Cleared.Add(why);
                        return;
                    }
                }
            }
        }
        throw new InvalidDataException();
    }

    static async Task Basic()
    {
        await Observe();
        await Open("first.mp4");
        await Generate("sampleOpen", 0, 6);
        await Capture("first", 0, 0, 0, true);
        await Click("samplePlay");
        await Expect("playing", "v&&!v.paused&&v.currentTime>1.08");
        await Capture("playing", 0, 1, 0, false);
        await Click("samplePlay");
        await Capture("paused", 0, 1, 0, true);
        await Seek(600000);
        await Capture("seek", 0, 3, 0, true);
        await CloseSample();
        await Click("sourceBack");
        await Expect("focus", "!e('sourceDialog').open && document.activeElement.classList.contains('inspectButton')");
    }

    static async Task SaveLabels()
    {
        await Expect("edit", "pick('first.mp4','.infoButton')&&!pick('first.mp4','.infoButton').disabled" +
            " && (pick('first.mp4','.infoButton').click(),true)");
        await Expect("draft", "e('infoDialog').open && e('infoName').textContent==='first.mp4'" +
            " && enabled('editGoal') && (fill('editGoal','步法练习'),true)");
        await Click("infoCheck");
        await Expect("review", "!e('infoCompare').hidden && document.querySelectorAll('#infoCompare .change').length===1");
        await Click("infoSave");
        await Expect("saved", "!e('infoDialog').open && enabled('findVideos') && e('searchNote').textContent==='录像资料已保存。'");
    }

    static async Task More(Form studio)
    {
        await Open("second.mp4");
        await Expect("cancel-start", "(e('sampleOpen').click(),true)");
        await Click("sampleClose");
        await Expect("cancelled", "panel.dataset.state==='idle' && !v && enabled('sampleOpen')");
        await Expect("start-at", "(fill('sampleStart','4.21'),true)");
        await Generate("sampleOpen", 3, 5);
        await Capture("short", 1, 3, 3, true);
        await Seek(840000);
        await Capture("held", 1, 6, 3, true);
        await CloseSample();
        await Generate("sampleEnd", 7, 1);
        await Capture("tail", 1, 7, 7, true);
        await Click("samplePlay");
        await Expect("ended", "v && v.ended && v.paused");
        await Capture("ended", 1, 7, 7, true);
        await CloseSample();
        await Click("sourceBack");
        await Expect("writer-done", "!e('sourceDialog').open && enabled('findVideos')");

        using (var reader = Create("viewer"))
        {
            view = (WebView2)reader.Controls[0];
            reader.Show();
            await Expect("read-only", "e('mode').dataset.access==='read' && enabled('findVideos')");
            await Observe();
            await Open("first.mp4");
            await Generate("sampleOpen", 0, 6);
            await Capture("reader", 0, 0, 0, true);
            await Expect("buffered", "v && v.buffered.length===1 && v.buffered.start(0)<=0.001" +
                " && v.buffered.end(0)>=v.duration-0.001");
            // The reader is paused after prefetch, so no new media request is needed for playback.
            // Only the second, read-only StudioWindow owns an active media lease.
            view = (WebView2)studio.Controls[0];
            long change = Clock.ElapsedMilliseconds;
            await SaveLabels();
            view = (WebView2)reader.Controls[0];
            await Expect("stale", "q.state==='failed' && q.hint==='stale' && panel.dataset.state==='failed'" +
                " && enabled('sourceBack') && !v", 6000);
            await CheckCleared("revision");
            revisionMs = Clock.ElapsedMilliseconds - change;
            await Click("sourceBack");
            await Expect("read-closed", "!e('sourceDialog').open && enabled('refresh')");
            await Click("refresh");
            // Refresh returns the compact page without labels. Request the
            // detailed catalog and verify the updated value on the right row.
            await Click("findVideos");
            await Expect("refreshed", "enabled('findVideos') && " +
                "e('recordings').querySelectorAll('li').length===2 && !!pick('second.mp4','.inspectButton') && " +
                "pick('first.mp4','.record-value')?.textContent==='步法练习' && " +
                "pick('first.mp4','.inspectButton').closest('li').querySelectorAll('.record-value').length===1 && " +
                "!pick('second.mp4','.record-value')");
            await Open("first.mp4");
            await Generate("sampleEnd", 7, 1);
            await Capture("retry", 0, 7, 7, true);
            // Close while the core still holds the reference. The parent checks the files afterward.
            reader.Close();
        }
        view = (WebView2)studio.Controls[0];
    }

    static Form Create(string profile)
    {
        var args = new object[] { Directory.CreateDirectory(profile).FullName, Path.GetFullPath("work"), false };
        var form = (Form)Activator.CreateInstance(window, Private, null, args, null);
        form.ShowInTaskbar = false;
        return form;
    }

    static async Task Diagnose()
    {
        try
        {
            string values = await Eval(@"return [Boolean(panel),['idle','preparing','loading','ready','closing','failed'].indexOf(panel?.dataset.state),
                Boolean(v),v?.readyState,v?.error?.code,Math.round((v?.currentTime||0)*1000),
                ['preparing','ready','frame','closed','failed'].indexOf(q?.state),
                ['busy','timeout','expired','tool','archive','format','denied','stale','invalid','missing'].indexOf(q?.hint),
                Boolean(p?.textContent),v?.paused,q?.generation||0,
                q?.current?.isConnected, q?.current?.paused, q?.current?.hasAttribute('src'),
                Boolean(q?.current?.currentSrc), q?.current?.readyState, q?.current?.networkState,
                q?.current?.buffered?.length, q?.current?.videoWidth, q?.current?.videoHeight]");
            Console.Error.WriteLine("state " + values);
        }
        catch (Exception) { Console.Error.WriteLine("unavailable"); }
    }

    static void Fail(Exception ex)
    {
        passed = false;
        Failures.Add(stage);
        Console.Error.WriteLine(stage + " " + ex.GetBaseException().GetType().Name + " " + failedCode);
    }

    [STAThread]
    public static int Main(string[] args)
    {
        try
        {
            if (AppDomain.CurrentDomain.IsDefaultAppDomain())
            {
                var options = new AppDomainSetup { ApplicationBase = Path.GetDirectoryName(args[0]) };
                var domain = AppDomain.CreateDomain("Playback", null, options);
                return domain.ExecuteAssembly(Assembly.GetExecutingAssembly().Location, args);
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            calibration = Json.Deserialize<int[][][]>(Console.ReadLine());
            window = Assembly.LoadFrom(args[0]).GetType("StudioWindow", true);
            using (var studio = Create("profile"))
            {
                view = (WebView2)studio.Controls[0];
                studio.Shown += async delegate {
                    try
                    {
                        await Expect("ready-window", "enabled('importPick') && enabled('findVideos')");
#if QUALITY_TEST
                        await Quality(studio);
#elif TRANSFER_TEST
                        await Transfers(studio);
#elif SOUND_TEST
                        await Sound(studio, args[1]);
#else
                        await Basic();
                        if (calibration.Length == 2) await More(studio);
#endif
                        Check(failedCode == 0);
                        passed = true;
                    }
                    catch (Exception ex) { Fail(ex); }
                    if (!passed) await Diagnose();
#if QUALITY_TEST
                    if (!passed) { studio.Dispose(); Application.ExitThread(); return; }
#endif
                    studio.Close();
                };
                Application.ThreadException += (s,e) => { Fail(e.Exception); Application.Exit(); };
                Application.Run(studio);
            }
            Console.WriteLine(Json.Serialize(new { passed, failures = Failures, captures = Captures,
#if QUALITY_TEST
                quality = QualityChecks, courtErrors = CourtErrors,
#elif TRANSFER_TEST
                transfers = TransferResults,
#endif
                requests = Requests, responses = Responses, cleared = Cleared, residual = Residual, revisionMs }));
            return passed && Failures.Count == 0 ? 0 : 1;
        }
        catch (Exception ex) { Fail(ex); return 1; }
    }
}
