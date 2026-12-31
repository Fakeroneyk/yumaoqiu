// Non-activating test entry. Feed real File objects through the WebView input.
using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;

internal sealed partial class LiteWindow
{
    protected override bool ShowWithoutActivation { get { return true; } }
    protected override CreateParams CreateParams
    {
        get { var p = base.CreateParams; p.ExStyle |= 0x08000000; return p; }
    }

    async Task<string> Js(string expression)
    {
        return await view.ExecuteScriptAsync(expression);
    }

    async Task WaitFor(string name, string expression)
    {
        var watch = Stopwatch.StartNew();
        while (watch.ElapsedMilliseconds < 28000)
        {
            if (view.CoreWebView2 != null && await Js("!!(" + expression + ")") == "true") return;
            await Task.Delay(75);
        }
        Console.WriteLine("timeout " + name);
        Console.WriteLine(await Js("[document.readyState, typeof rallyDirty, document.querySelector('#status')?.textContent,document.querySelector('video')?.videoWidth,document.querySelector('video')?.currentTime,window.events]"));
        throw new TimeoutException();
    }

    async Task SelectFile(string name, string id = "videoFile")
    {
        var web = view.CoreWebView2;
        var res = await web.CallDevToolsProtocolMethodAsync("Runtime.evaluate",
            "{\"expression\":\"document.getElementById('" + id + "')\"}");
        var json = new JavaScriptSerializer();
        var element = json.DeserializeObject(res) as System.Collections.Generic.Dictionary<string, object>;
        var node = (System.Collections.Generic.Dictionary<string, object>)element["result"];
        string parameter = json.Serialize(new {objectId = node["objectId"], files = new[] {Path.GetFullPath(name)}});
        await web.CallDevToolsProtocolMethodAsync("DOM.setFileInputFiles", parameter);
    }

    static string Legacy(string json)
    {
        int end = json.LastIndexOf(",\"sha256\":", StringComparison.Ordinal);
        string book = json.Substring(8, end - 8).Replace("对齐-", "简版-");
        using (var hash = System.Security.Cryptography.SHA256.Create())
        {
            string digest = BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(book))).Replace("-", "").ToLowerInvariant();
            return "{\"book\":" + book + ",\"sha256\":\"" + digest + "\"}";
        }
    }

    async Task DragBoardCorner(string type, int x, int y)
    {
        var json = new JavaScriptSerializer();
        var rect = json.Deserialize<double[]>(await Js(@"(()=>{
            const r=el('boardCanvas').getBoundingClientRect(), w=v().videoWidth, h=v().videoHeight;
            return [r.x+r.width/2,r.y+r.height/2,Math.min(r.width/w,r.height/h),w/2,h/2]
        })()"));
        string options = json.Serialize(new {type, x=rect[0]+(x-rect[3])*rect[2], y=rect[1]+(y-rect[4])*rect[2],
            button="left", buttons=type=="mouseReleased" ? 0 : 1, clickCount=1});
        await view.CoreWebView2.CallDevToolsProtocolMethodAsync("Input.dispatchMouseEvent", options);
    }

    async Task ExpandScan()
    {
        await WaitFor("more controls", "el('moreScan').getClientRects().length && !el('moreScan').disabled && !el('scan').getClientRects().length");
        await Js("el('moreScan').click()");
        await WaitFor("quick scan available", "el('scan').getClientRects().length && !el('scan').disabled");
    }

    static async Task WaitForPrompt(Func<bool> ready)
    {
        for (int i = 0; i < 150; i++)
        {
            if (ready()) return;
            await Task.Delay(60);
        }
        throw new TimeoutException("native event");
    }

    async Task CheckBoardUpdate(string file, int startMs, int endMs, int? updateMs, string saved, bool expectDifference = false)
    {
        const string pending = @"el('home').textContent==='0' && el('away').textContent==='0'
          && Array.from(el('rows').querySelectorAll('.game select'), s=>s.value).join(',')==='pending'";
        await SelectFile(file);
        await WaitFor(file, "v()?.videoWidth===640 && !el('mark').disabled");
        await Js("v().pause();v().currentTime=" + startMs + "/1000");
        await WaitFor("board start", "!v().seeking && v().readyState>=2 && Math.round(v().currentTime*1000)===" + startMs);
        await Js("el('mark').click();v().currentTime=" + endMs + "/1000");
        await WaitFor("board end", "!v().seeking && v().readyState>=2 && Math.round(v().currentTime*1000)===" + endMs);
        await Js("el('pending').click();el('issue').click()");
        await WaitFor("review board", pending + " && !el('reviewBox').hidden && !el('A').disabled && !v().seeking && v().readyState>=2");
        await Js("v().pause();el('selectBoard').click()");
        await WaitFor("frame board", "!el('boardCanvas').hidden");
        await DragBoardCorner("mousePressed", 34, 26);
        await DragBoardCorner("mouseMoved", 190, 86);
        await DragBoardCorner("mouseReleased", 190, 86);
        await WaitFor("use left side", "!el('boardLeft').disabled");
        await Js("el('boardLeft').click()");
        await WaitFor("board result " + file, pending + " && el('boardHint').dataset.state==='ready'");
        if (updateMs.HasValue)
        {
            await WaitFor("single point advice", "el('boardHint').textContent.includes('建议我方') && el('boardAfter')");
            await Js("el('boardAfter').click()");
            await WaitFor("view evidence", pending + " && v().paused && !v().seeking && v().readyState>=2 && v().currentTime*1000>=" + updateMs.Value);
        }
        else if (expectDifference)
        {
            await WaitFor("score difference", @"['已记比分','1∶0','0∶0','我方','多 1 分'].every(s=>el('boardHint').textContent.includes(s))
              && el('boardHint').querySelector('#boardBefore canvas') && el('boardHint').querySelectorAll('canvas').length===1
              && !el('boardAfter') && !el('boardMiddle') && !el('boardBreak')");
            await Js("el('boardBefore').click()");
            await WaitFor("view opening score", pending + @" && v().paused && !v().seeking && v().readyState>=2
              && Math.abs(v().currentTime-5.58)<0.002");
        }
        else
        {
            await WaitFor("reject flash", @"el('boardHint').textContent.includes('请手动核对')
              && !/建议|读取中断|画面不足/.test(el('boardHint').textContent) && !el('boardAfter') && !el('boardBreak')");
        }
        await Js("el('exitReview').click()");
        await WaitFor("exit without scoring", pending + " && el('reviewBox').hidden && el('issue').textContent==='1 球待确认'");
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists(saved));
        await WaitFor("save pending point", "!el('confirmSave').hidden");
        string book = File.ReadAllText(saved);
        if (book.Contains("\"seq\":2") || !book.Contains("\"choice\":\"pending\",\"start\":" + startMs +
            ",\"end\":" + endMs + ",")) throw new InvalidDataException();
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("board cleared", "!v() && !rallyDirty()");
    }

    internal async Task Exercise()
    {
        await WaitFor("page", "typeof rallyDirty === 'function'");
        int prompts = 0, downloads = 0;
        discard = () => { prompts++; return false; };
        view.CoreWebView2.PermissionRequested += (s, e) =>
            Console.WriteLine("permission " + e.PermissionKind + " " + e.State + " user=" + e.IsUserInitiated);
        view.CoreWebView2.DownloadStarting += (s, e) => {
            Console.WriteLine("download " + e.DownloadOperation.MimeType + " cancel=" + e.Cancel);
            if (!e.Cancel)
            {
                var suffix = e.DownloadOperation.MimeType == "text/plain" ? ".txt" : ".json";
                e.ResultFilePath = Path.GetFullPath("saved" + (++downloads) + suffix);
                e.Handled = true;
            }
        };
        await Js(@"window.events=[];window.el=id=>document.getElementById(id);
          window.v=()=>document.querySelector('video');
          chrome.webview.addEventListener('message', e=>events.push(e.data.split('/')[0]));");
        await SelectFile("direct.mp4");
        await WaitFor("direct", "v()?.videoWidth===480 && !el('A').disabled");
        await WaitFor("video duration", "events.includes('length')");
        Console.WriteLine("PASS direct");
        await Js("v().currentTime=1.5");
        await WaitFor("direct seek", "!v().seeking && v().currentTime>=1.4");
        await Js("el('A').click()");
        Close();
        await WaitForPrompt(() => prompts == 1 && view.Enabled);
        await WaitFor("close protection", "rallyDirty() && el('home').textContent==='1'");
        await Js(@"const cancel=el('cancelPreview');const observer=new MutationObserver(()=>{
           if(!cancel.hidden){observer.disconnect();cancel.click()}
         });observer.observe(cancel,{attributes:true});v().dispatchEvent(new Event('error'))");
        await WaitFor("cancel", "!el('restore').disabled && !v() && el('status').textContent.includes('取消') && rallyDirty()");
        Console.WriteLine("PASS refused discard, conversion cancel retained point");
        await SelectFile("direct.mp4");
        await WaitFor("retry", "v()?.videoWidth===480 && !el('A').disabled && !v().seeking");
        await Js("v().currentTime=2.5;v().dispatchEvent(new Event('error'))");
        await WaitFor("seek fallback", "events.includes('ready') && !!v() && !el('A').disabled && !v().seeking");
        await WaitFor("preserve", "el('home').textContent==='1' && rallyDirty() && Math.abs(v().currentTime-2.5)<0.15");
        Console.WriteLine("PASS seek failure recovery, unsaved point");
        await Js("el('save').click()");
        await WaitFor("save", "!el('confirmSave').hidden && rallyDirty()");
        await WaitForPrompt(() => File.Exists("saved1.json"));
        if (!File.ReadAllText("saved1.json").Contains("sha256")) throw new InvalidDataException();
        await Js("el('confirmSave').click();el('reset').click()");
        await SelectFile("broken.mp4");
        await WaitFor("reject", "!el('restore').disabled && !v() && el('status').classList.contains('error')");
        Console.WriteLine("PASS damaged source");
        await Js("window.events=[]");
        await SelectFile("单局 & 4K.mp4");
        await WaitFor("HEVC", "v()?.videoWidth>0 && !el('A').disabled");
        Console.WriteLine("HEVC width and events " + await Js("[v().videoWidth, events]"));
        await Js("v().currentTime=Math.min(4.5,v().duration)");
        await WaitFor("seek near end", "!v().seeking && v().readyState>=2 && v().currentTime>=3.95");
        await Js("el('B').click();el('save').click()");
        await WaitFor("save HEVC", "el('away').textContent==='1' && !el('confirmSave').hidden");
        await WaitForPrompt(() => File.Exists("saved2.json"));
        string json = File.ReadAllText("saved2.json");
        if (json.Contains(".mp4") || !json.Contains("\"end\":4000")) throw new InvalidDataException();
        Console.WriteLine("PASS downloads and visual end 4000");
        await Js("el('confirmSave').click();el('reset').click()");
        await SelectFile("saved2.json", "bookFile");
        await WaitFor("restore", "el('away').textContent==='1' && !v()");
        await SelectFile("direct.mp4");
        await WaitFor("mismatch", "!el('restore').disabled && !v() && el('status').textContent.includes('不匹配')");
        await SelectFile("单局 & 4K.mp4");
        await WaitFor("resume", "v()?.currentTime>=3.94 && el('away').textContent==='1' && !v().seeking");
        Console.WriteLine("PASS restore original, mismatch retained");
        await ExpandScan();
        await Js("el('scan').click()");
        await WaitFor("motion", "!el('clips').hidden");
        await Js("el('rows').querySelector('button').click()");
        await WaitFor("replay", "v().currentTime<3.8 && !v().paused");
        Console.WriteLine("PASS motion and replay");
        await Js("v().pause();el('export').click()");
        await WaitForPrompt(() => File.Exists("saved3.txt"));
        if (!File.ReadAllText("saved3.txt").Contains("对方得分")) throw new InvalidDataException();
        await Js("el('reset').click();window.events=[]");
        await SelectFile("offset.mp4");
        await WaitFor("aligned", "events.includes('align') && events.includes('ready') && !el('A').disabled");
        await Js("v().currentTime=3.75");
        await WaitFor("aligned seek", "v().currentTime===3.75 && !v().seeking && v().readyState>=2");
        await Js("el('A').click();el('save').click()");
        await WaitForPrompt(() => File.Exists("saved4.json"));
        string aligned = File.ReadAllText("saved4.json");
        if (!aligned.Contains("对齐-") || !aligned.Contains("\"end\":3750")) throw new InvalidDataException();
        File.WriteAllText("earlier.json", Legacy(aligned), new UTF8Encoding(false));
        await Js("el('confirmSave').click();el('reset').click()");
        await SelectFile("earlier.json", "bookFile");
        await WaitFor("old book", "el('home').textContent==='1' && !el('restore').disabled");
        await SelectFile("offset.mp4");
        await WaitFor("old refused", "!v() && el('status').textContent.includes('时间轴') && el('home').textContent==='1'");
        await SelectFile("saved4.json", "bookFile");
        await WaitFor("open aligned book", "!el('restore').disabled");
        await SelectFile("offset.mp4");
        await WaitFor("aligned resume", "v()?.currentTime===3.75 && !v().seeking && el('home').textContent==='1'");
        Console.WriteLine("PASS report, one-second audio lead, old timeline refused, aligned resume");

        // Insert a real player error during the asynchronous read of a
        // different game's saved JSON. Keep the first source and its score.
        await Js("v().pause();el('reset').click();window.events=[]");
        await SelectFile("direct.mp4");
        await WaitFor("first game", "v()?.videoWidth===480 && !el('A').disabled");
        await Js(@"const originalText=File.prototype.text;
          File.prototype.text=async function(){
            File.prototype.text=originalText;
            v().dispatchEvent(new Event('error'));
            return originalText.call(this)
          }");
        await SelectFile("saved2.json", "bookFile");
        await WaitFor("no mixing", "events.includes('ready') && !el('A').disabled && v()?.videoWidth===480 && el('filename').textContent==='direct.mp4' && el('away').textContent==='0' && !rallyDirty()");
        Console.WriteLine("PASS read interrupted, no foreign score");
        await Js("v().currentTime=3");
        await WaitFor("new end", "!v().seeking && v().readyState>=2");
        await Js("el('A').click();document.querySelector('#rows .adjust').click();v().currentTime=1.5");
        await WaitFor("new start", "!v().seeking && v().readyState>=2");
        await Js("el('setStart').click();el('applyTime').click();v().currentTime=0");
        await WaitFor("gap", "!v().seeking && v().readyState>=2");
        await Js("el('mark').click();v().currentTime=1");
        await WaitFor("gap end", "!v().seeking && v().readyState>=2");
        await Js("el('pending').click();el('save').click()");
        await WaitForPrompt(() => File.Exists("saved5.json"));
        await WaitFor("saved insert", "!el('confirmSave').hidden && el('home').textContent==='1'");
        await Js("el('confirmSave').click();el('reset').click()");
        await SelectFile("saved5.json", "bookFile");
        await WaitFor("saved gap", "el('issue').textContent==='1 球待确认' && el('home').textContent==='1'");
        await SelectFile("direct.mp4");
        await WaitFor("reopened gap", "v()?.currentTime===3 && !v().seeking && !el('A').disabled");
        await Js("el('undo').click()");
        await WaitFor("undo insert", "el('count').textContent==='已记 1 球' && el('home').textContent==='1'");
        Console.WriteLine("PASS adjust, insert, reopen and undo");
        await Js("el('redo').click();el('issue').click()");
        await WaitFor("review inserted rally", "!el('reviewBox').hidden && !v().paused && !v().seeking && v().currentTime<1");
        await Js("v().pause()");
        await WaitFor("review ready", "!el('B').disabled && v().readyState>=2 && !v().seeking");
        await Js("el('B').click();el('B').click()");
        await WaitFor("one decision", @"el('reviewBox').hidden && el('issue').hidden && !el('B').disabled
          && el('home').textContent==='1' && el('away').textContent==='1'
          && Array.from(el('rows').querySelectorAll('select'), s=>s.value).join(',')==='A,B'");
        await Js("el('undo').click()");
        await WaitFor("undo decision", "el('issue').textContent==='1 球待确认' && el('away').textContent==='0' && el('count').textContent==='已记 2 球'");
        Console.WriteLine("PASS review inserted rally, double click and undo");
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists("saved6.json"));
        await WaitFor("saved again", "!el('confirmSave').hidden");
        await Js("el('confirmSave').click();el('reset').click()");
        await SelectFile("score.mp4");
        await WaitFor("score video", "v()?.videoWidth===640 && !el('pending').disabled");
        await Js("v().currentTime=3");
        await WaitFor("score at three", "v().currentTime===3 && !v().seeking && v().readyState>=2");
        await Js("el('pending').click();el('issue').click()");
        await WaitFor("review score", "!el('reviewBox').hidden && !el('B').disabled && v().readyState>=2 && !v().seeking");
        await Js("el('selectBoard').click()");
        await WaitFor("board setup", "!el('boardCanvas').hidden");
        await DragBoardCorner("mousePressed", 34, 26);
        await DragBoardCorner("mouseMoved", 190, 86);
        await DragBoardCorner("mouseReleased", 190, 86);
        await Js("el('boardLeft').click()");
        await WaitFor("suggestion only", @"el('boardHint').textContent.includes('建议我方')
          && el('rows').querySelector('select').value==='pending' && el('home').textContent==='0'");
        await Js("el('B').click()");
        await WaitFor("opposite decision", @"el('reviewBox').hidden && el('boardHint').textContent===''
          && el('home').textContent==='0' && el('away').textContent==='1' && el('count').textContent==='已记 1 球'");
        Console.WriteLine("PASS score evidence, suggestion does not override opposite manual decision");
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists("saved7.json"));
        await WaitFor("saved score", "!el('confirmSave').hidden");
        await Js("el('confirmSave').click();el('reset').click()");
        await SelectFile("full.mp4");
        await WaitFor("full video", "v()?.duration===18 && !el('fullScan').hidden && !el('fullScan').disabled");
        await Js("el('fullScan').click()");
        await WaitFor("full first", @"!el('reviewBox').hidden && el('reviewTitle').textContent.includes('1 / 3')
          && !rallyDirty() && el('count').textContent==='已记 0 球' && !el('A').disabled
          && !v().seeking && v().readyState>=2 && v().currentTime>=1 && v().currentTime<5");
        await Js("el('A').click()");
        await WaitFor("full second", @"el('reviewTitle').textContent.includes('2 / 3') && !el('pending').disabled
          && el('home').textContent==='1' && !v().seeking && v().readyState>=2 && v().currentTime>=7 && v().currentTime<11");
        await Js("el('pending').click()");
        await WaitFor("full third", @"el('reviewTitle').textContent.includes('3 / 3') && !el('B').disabled
          && el('count').textContent==='已记 1 球' && !v().seeking && v().readyState>=2 && v().currentTime>=13 && v().currentTime<17");
        await Js("el('B').click()");
        await WaitFor("full result", @"el('reviewBox').hidden && el('count').textContent==='已记 2 球'
          && el('home').textContent==='1' && el('away').textContent==='1' && el('fullResult').textContent.includes('跳过 1')");
        await Js("el('export').click()");
        await WaitForPrompt(() => File.Exists("saved8.txt"));
        string[] report = File.ReadAllLines("saved8.txt");
        int first = Array.IndexOf(report, "逐球记录") + 1;
        if (first == 0 || report.Length != first + 2 || !report[first].Contains("我方得分") ||
            !report[first + 1].Contains("对方得分") || !Array.Exists(report, line => line.Contains("本次已核对 2 条 · 跳过 1")) ||
            !Array.Exists(report, line => line.Contains("本局共 2 条记录，计分 2 条。")) ||
            !Array.Exists(report, line => line.Contains("我方 1 ∶ 1 对方"))) throw new InvalidDataException();
        Console.WriteLine("PASS full scan, skip middle, two points and report");
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists("saved9.json"));
        await WaitFor("saved full", "!el('confirmSave').hidden");
        await Js("el('confirmSave').click();el('reset').click()");
        await SelectFile("court.mp4");
        await WaitFor("mixed courts", "v()?.videoWidth===384 && !v().seeking && v().readyState>=2 && !el('fullScan').disabled");
        await ExpandScan();
        await Js("el('selectCourt').click()");
        await WaitFor("court controls locked", "!el('boardCanvas').hidden && el('A').disabled && el('applyCourt').disabled");
        await Js("el('cancelCourt').click()");
        await WaitFor("court cancel", "el('boardCanvas').hidden && el('clearCourt').hidden && !el('selectCourt').disabled && !rallyDirty()");
        await Js("el('selectCourt').click();el('boardCanvas').scrollIntoView({block:'center'})");
        await WaitFor("court draw", "!el('boardCanvas').hidden && el('boardCanvas').getClientRects().length");
        await DragBoardCorner("mousePressed", 96, 54);
        await DragBoardCorner("mouseMoved", 288, 162);
        await DragBoardCorner("mouseReleased", 288, 162);
        await WaitFor("court selection", "!el('applyCourt').disabled");
        await Js("el('applyCourt').click()");
        await WaitFor("court applied", "el('boardCanvas').hidden && !el('clearCourt').hidden && !el('fullScan').disabled");
        await Js("el('fullScan').click()");
        await WaitFor("selected court first", @"!el('reviewBox').hidden && el('reviewTitle').textContent.includes('1 / 2')
          && !el('pending').disabled && !v().seeking && v().currentTime>=1 && v().currentTime<5");
        await Js("el('pending').click()");
        await WaitFor("selected court second", @"el('reviewTitle').textContent.includes('2 / 2')
          && !el('pending').disabled && !v().seeking && v().currentTime>=8 && v().currentTime<12");
        await Js("el('pending').click()");
        await WaitFor("court review done", @"el('reviewBox').hidden && !el('clearCourt').hidden && !el('clearCourt').disabled
          && el('count').textContent==='已记 0 球' && el('fullResult').textContent.includes('跳过 2') && !rallyDirty()");
        await Js("el('clearCourt').click()");
        await WaitFor("court cleared", "el('clearCourt').hidden && !el('moreScan').hidden && !rallyDirty()");
        Console.WriteLine("PASS court cancel, isolate two rallies, skip both and clear");
        await Js("el('reset').click()");
        await SelectFile("walk.mp4");
        await WaitFor("walking gap video", "v()?.duration===16 && !el('fullScan').disabled");
        await Js("el('fullScan').click()");
        await WaitFor("before walk", @"!el('reviewBox').hidden && el('reviewTitle').textContent.includes('1 / 2')
          && !el('A').disabled && !v().seeking && v().readyState>=2 && v().currentTime<5 && !rallyDirty()");
        await Js("el('A').click()");
        await WaitFor("after walk", @"el('reviewTitle').textContent.includes('2 / 2') && el('home').textContent==='1'
          && !el('pending').disabled && !v().seeking && v().readyState>=2 && v().currentTime>=9");
        await Js("el('pending').click()");
        await WaitFor("walk summary", @"el('reviewBox').hidden && !el('walkList').hidden
          && el('walkList').querySelector('summary').textContent.includes('疑似走动 1 段')
          && el('count').textContent==='已记 1 球' && el('issue').hidden");
        await Js("el('walkList').querySelector('summary').click()");
        await WaitFor("walk correction", @"el('walkList').open && !el('walkList').inert && !v().seeking
          && v().readyState>=2 && el('walkList').querySelectorAll('.accept').length===1");
        await Js("el('walkList').querySelector('.accept').click()");
        await WaitFor("walk pending", @"el('walkList').hidden && el('issue').textContent==='1 球待确认'
          && el('home').textContent==='1' && el('away').textContent==='0'
          && Array.from(el('rows').querySelectorAll('select'), s=>s.value).join(',')==='pending,A'");
        await Js("el('undo').click()");
        await WaitFor("undo walk", @"!el('walkList').hidden && el('issue').hidden && el('count').textContent==='已记 1 球'
          && el('rows').querySelector('select').value==='A' && el('home').textContent==='1' && el('away').textContent==='0'");
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists("saved10.json"));
        await WaitFor("saved walk", "!el('confirmSave').hidden");
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("walk cleared", "!v() && el('walkList').hidden && !rallyDirty()");
        Console.WriteLine("PASS split walking gap, add pending, undo and retain first manual point");
        await SelectFile("replay.mp4");
        await WaitFor("replay video", "v()?.duration===16 && !el('fullScan').disabled");
        await Js("el('fullScan').click()");
        await WaitFor("original rally", @"!el('reviewBox').hidden && el('reviewTitle').textContent.includes('1 / 2')
          && el('repeatHint').hidden && !el('A').disabled && !v().seeking && v().readyState>=2 && v().currentTime<7");
        await Js("el('A').click()");
        const string noSplit = "(!el('splitRally') || el('splitRally').hidden || el('splitRally').disabled)";
        const string repeat = noSplit + @" && !el('reviewBox').hidden && !el('repeatHint').hidden && el('A').disabled && el('B').disabled
          && !el('mark').disabled && !v().seeking && v().readyState>=2 && v().currentTime>=8 && v().currentTime<15";
        await WaitFor("possible repeat", repeat + " && el('reviewTitle').textContent.includes('2 / 2')");
        await Js("el('originalClip').click()");
        await WaitFor("compare original", noSplit + @" && !v().seeking && v().readyState>=2 && v().currentTime<7
          && el('A').disabled && el('B').disabled && el('let').disabled && !el('reviewAgain').disabled");
        await Js("el('reviewAgain').click()");
        await WaitFor("back to repeat", repeat);
        await Js("el('mark').click()");
        await WaitFor("excluded repeat", @"el('reviewBox').hidden && el('count').textContent==='已记 1 球'
          && el('home').textContent==='1' && el('away').textContent==='0'
          && Array.from(el('rows').querySelectorAll('.game select'), s=>s.value).join(',')==='replay,A'");
        await Js("el('undo').click()");
        await WaitFor("undo repeat", @"!el('fullScan').disabled && el('rows').querySelectorAll('.game').length===1
          && el('rows').querySelector('select').value==='A'");
        await Js("el('fullScan').click()");
        await WaitFor("repeat on rescan", repeat);
        await Js("el('newRally').click()");
        await WaitFor("allow new rally", @"!el('B').disabled && !v().seeking && v().readyState>=2
          && v().currentTime>=8 && v().currentTime<15");
        await Js("el('B').click()");
        await WaitFor("two distinct rallies", @"el('reviewBox').hidden && el('count').textContent==='已记 2 球'
          && el('home').textContent==='1' && el('away').textContent==='1'
          && Array.from(el('rows').querySelectorAll('.game select'), s=>s.value).join(',')==='B,A'");
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists("saved11.json"));
        await WaitFor("saved replay", "!el('confirmSave').hidden");
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("replay cleared", "!v() && !rallyDirty()");
        Console.WriteLine("PASS compare repeat, exclude, undo, rescan and confirm as new rally");
        await SelectFile("saved11.json", "bookFile");
        await WaitFor("restore both points", "el('home').textContent==='1' && el('away').textContent==='1'");
        await SelectFile("replay.mp4");
        await WaitFor("restore replay", "v()?.duration===16 && !v().seeking && !el('undo').disabled");
        await Js("el('undo').click()");
        const string firstPoint = @"el('count').textContent==='已记 1 球'
          && el('home').textContent==='1' && el('away').textContent==='0'";
        await WaitFor("retain first point", firstPoint + " && !el('fullScan').disabled");
        await Js("el('fullScan').click()");
        await WaitFor("block let on repeat", repeat + " && el('let').disabled");
        await Js("el('newRally').click()");
        await WaitFor("allow let", @"!el('let').hidden && !el('let').disabled && !v().seeking && v().readyState>=2
          && v().currentTime>=8 && v().currentTime<15");
        await Js("el('let').click()");
        const string letRow = firstPoint + @" && el('reviewBox').hidden
          && Array.from(el('rows').querySelectorAll('.game select:not(.server)'), s=>s.value).join(',')==='let,A'
          && el('rows').querySelectorAll('select.server').length===1
          && el('rows').querySelector('.game').querySelector('select.server')?.offsetWidth>0";
        const string unknownServer = letRow + @" && el('rows').querySelector('select.server').value===''
          && el('rows').querySelector('select.server').selectedOptions[0].textContent.includes('待核')";
        await WaitFor("let without inferred server", unknownServer);
        await Js("el('undo').click()");
        await WaitFor("undo let", firstPoint + @" && !el('redo').disabled && !el('rows').querySelector('select.server')
          && el('rows').querySelectorAll('.game').length===1 && el('rows').querySelector('select').value==='A'");
        await Js("el('redo').click()");
        await WaitFor("redo let", unknownServer + " && !el('rows').inert && !el('rows').querySelector('select.server').disabled");
        await Js(@"{const server=el('rows').querySelector('select.server');
          server.value='A';server.dispatchEvent(new Event('change',{bubbles:true}))}");
        const string homeServer = letRow + @" && el('rows').querySelector('select.server').value==='A'
          && el('rows').querySelector('select.server').selectedOptions[0].textContent.includes('我方')";
        await WaitFor("confirm server", homeServer);
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists("saved12.json"));
        await WaitFor("saved let", "!el('confirmSave').hidden");
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("let cleared", "!v() && !rallyDirty() && !el('rows').querySelector('select.server')");
        await SelectFile("saved12.json", "bookFile");
        await WaitFor("restore let", homeServer);
        await SelectFile("replay.mp4");
        await WaitFor("reopen let", homeServer + " && v()?.duration===16 && !v().seeking && !el('reset').disabled && !rallyDirty()");
        await Js("el('reset').click()");
        await WaitFor("next match", "!v() && !rallyDirty()");
        Console.WriteLine("PASS let guard, unchanged score, undo, redo and restore confirmed server");
        await SelectFile("full.mp4");
        await WaitFor("split source", "v()?.duration===18 && !el('fullScan').disabled");
        await Js("el('fullScan').click()");
        await WaitFor("candidate to split", @"!el('reviewBox').hidden && el('reviewTitle').textContent.includes('1 / 3')
          && !el('A').disabled && !v().seeking && v().readyState>=2 && v().currentTime>=1 && v().currentTime<5");
        await Js("v().pause();v().currentTime=3");
        await WaitFor("split position", @"v().paused && !v().seeking && v().readyState>=2 && v().currentTime===3
          && !el('splitRally').hidden && !el('splitRally').disabled");
        await Js("el('splitRally').click()");
        const string choices = "Array.from(el('rows').querySelectorAll('.game select:not(.server)'), s=>s.value).join(',')";
        await WaitFor("two pending halves", choices + @"==='pending,pending' && el('reviewTitle').textContent.includes('1 / 4')
          && el('home').textContent==='0' && el('away').textContent==='0' && !el('A').disabled
          && !v().seeking && v().readyState>=2 && v().currentTime>=1 && v().currentTime<3");
        await Js("el('A').click()");
        const string halfScored = choices + @"==='pending,A' && el('home').textContent==='1' && el('away').textContent==='0'
          && el('count').textContent==='已记 2 球'";
        const string rightHalf = halfScored + @" && !el('reviewBox').hidden && !el('B').disabled && !v().seeking
          && v().readyState>=2 && v().currentTime>=3 && v().currentTime<5";
        await WaitFor("second half", rightHalf + " && el('reviewTitle').textContent.includes('2 / 4')");
        await Js("el('exitReview').click()");
        const string onePending = halfScored + " && !el('issue').hidden && el('issue').textContent==='1 球待确认'";
        await WaitFor("leave half scored", onePending + " && !el('save').disabled");
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists("saved13.json"));
        if (!File.ReadAllText("saved13.json").Contains("\"cut\":3000")) throw new InvalidDataException();
        await WaitFor("saved split", "!el('confirmSave').hidden");
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("split cleared", "!v() && !rallyDirty() && !el('rows').querySelector('.game')");
        await SelectFile("saved13.json", "bookFile");
        await WaitFor("restore split", onePending);
        await SelectFile("full.mp4");
        await WaitFor("reopen split", onePending + " && v()?.duration===18 && !v().seeking && !el('fullScan').disabled");
        await Js("el('fullScan').click()");
        await WaitFor("only right half on rescan", rightHalf + " && el('reviewTitle').textContent.includes('1 / 3')");
        await Js("el('B').click()");
        const string bothScored = choices + "==='B,A' && el('home').textContent==='1' && el('away').textContent==='1'";
        await WaitFor("next unsplit candidate", bothScored + " && el('reviewTitle').textContent.includes('2 / 3')");
        await Js("el('exitReview').click()");
        await WaitFor("split complete", bothScored + @" && el('issue').hidden && !el('undo').disabled
          && el('insight').textContent.includes('本局共 2 条记录，计分 2 条。')
          && el('fullResult').textContent.includes('本次已核对 1 条')");
        await Js("el('undo').click()");
        await WaitFor("undo second half", onePending + " && !el('redo').disabled");
        await Js("el('redo').click()");
        await WaitFor("redo second half", bothScored + " && el('issue').hidden && !el('save').disabled");
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists("saved14.json"));
        await WaitFor("saved both halves", "!el('confirmSave').hidden");
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("both halves cleared", "!v() && !rallyDirty()");
        Console.WriteLine("PASS split, save first point, rescan once, score second, undo and redo");
        const string gapReady = "v()?.duration===14 && !v().seeking && !el('fullScan').disabled";
        const string singleClip = @"!el('reviewBox').hidden && el('reviewTitle').textContent.includes('1 / 1')
          && (!el('joinRally') || el('joinRally').hidden) && !el('A').disabled && !v().seeking && v().readyState>=2";
        await SelectFile("slow.mp4");
        await WaitFor("slow movement", gapReady);
        await Js("el('fullScan').click()");
        await WaitFor("continuous motion", singleClip + " && !rallyDirty() && !el('rows').querySelector('.game')");
        await Js("el('exitReview').click();el('reset').click()");
        await WaitFor("slow cleared", "!v() && !rallyDirty()");
        await SelectFile("gap.mp4");
        await WaitFor("still gap", gapReady);
        await Js("el('fullScan').click()");
        await WaitFor("offer join", @"!el('reviewBox').hidden && el('reviewTitle').textContent.includes('1 / 2')
          && !el('joinRally').hidden && !el('joinRally').disabled && !rallyDirty() && !v().seeking && v().readyState>=2");
        await Js("el('joinRally').click()");
        const string joinedPending = choices + "==='pending' && el('home').textContent==='0' && el('away').textContent==='0'";
        await WaitFor("one joined pending", singleClip + " && " + joinedPending);
        await Js("el('exitReview').click();el('undo').click()");
        await WaitFor("undo join", "!el('redo').disabled && el('count').textContent==='已记 0 球' && !el('rows').querySelector('.game')");
        await Js("el('redo').click()");
        await WaitFor("redo join", joinedPending + " && !el('issue').hidden && el('issue').textContent==='1 球待确认'");
        await Js("el('fullScan').click()");
        await WaitFor("rescan joined pending", singleClip + " && " + joinedPending);
        await Js("el('A').click()");
        const string scoredOnce = firstPoint + " && el('reviewBox').hidden && el('issue').hidden && " + choices + "==='A'";
        await WaitFor("score joined once", scoredOnce);
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists("saved15.json"));
        await WaitFor("save join", "!el('confirmSave').hidden");
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("join cleared", "!v() && !rallyDirty()");
        await SelectFile("saved15.json", "bookFile");
        await WaitFor("restore join", scoredOnce);
        await SelectFile("gap.mp4");
        await WaitFor("reopen join", gapReady);
        await Js("el('fullScan').click()");
        await WaitFor("no repeat after join", scoredOnce + " && el('fullResult').textContent.includes('没有新的待核片段') && !rallyDirty()");
        await Js("el('reset').click()");
        await WaitFor("joined game cleared", "!v() && !rallyDirty()");
        Console.WriteLine("PASS slow motion, join still gap, undo, redo, score once and rescan saved point");
        const string breakReady = "v()?.duration===248 && !v().seeking && !el('fullScan').disabled";
        await SelectFile("break.mp4");
        await WaitFor("long break source", breakReady);
        await Js("el('fullScan').click()");
        await WaitFor("score before break", @"!el('reviewBox').hidden && el('reviewTitle').textContent.includes('1 / 4')
          && !el('A').disabled && !v().seeking && v().readyState>=2 && v().currentTime>=1 && v().currentTime<5");
        await Js("el('A').click()");
        const string longBreak = firstPoint + @" && !el('reviewBox').hidden && el('A').disabled && el('B').disabled
          && el('sameGame')?.offsetWidth>0 && el('endGame')?.offsetWidth>0 && !el('sameGame').disabled && !el('endGame').disabled
          && !el('sameGame').closest('[inert]') && !v().seeking && v().readyState>=2 && v().currentTime>=113 && v().currentTime<127";
        await WaitFor("check next game", longBreak + " && el('reviewTitle').textContent.includes('2 / 4')");
        await Js("el('endGame').click()");
        const string manualEnd = scoredOnce + " && el('clearEnd')?.offsetWidth>0 && !el('clearEnd').disabled";
        await WaitFor("end at first point", manualEnd + " && !el('save').disabled");
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists("saved16.json"));
        await WaitFor("save manual end", "!el('confirmSave').hidden");
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("manual end cleared", "!v() && !rallyDirty()");
        await SelectFile("saved16.json", "bookFile");
        await WaitFor("restore first point", scoredOnce);
        await SelectFile("break.mp4");
        await WaitFor("reopen manual end", breakReady + " && " + manualEnd + " && !rallyDirty()");
        await Js("el('fullScan').click()");
        const string changedScan = manualEnd + @" && !el('fullResult').hidden && el('fullResult').textContent.includes('局末')
          && !el('rows').inert && !el('fullScan').textContent.includes('取消') && rallyDirty()
          && el('state').textContent.includes('查找结果未保存')";
        await WaitFor("scan only first game", changedScan);
        int beforeScanClose = prompts;
        Close();
        await WaitForPrompt(() => prompts == beforeScanClose + 1 && view.Enabled);
        await WaitFor("retain changed scan after refused close", breakReady + " && " + changedScan);
        Console.WriteLine("PASS changed scan requires save, refused close retains original point and end");
        await Js("el('clearEnd').click()");
        await WaitFor("remove manual end", scoredOnce + " && !el('clearEnd')?.offsetWidth && !el('fullScan').disabled && rallyDirty()");
        await Js("el('fullScan').click()");
        await WaitFor("check break again", longBreak + " && el('reviewTitle').textContent.includes('1 / 3')");
        await Js("el('sameGame').click()");
        await WaitFor("resume after break", firstPoint + @" && !el('A').disabled && !el('B').disabled
          && !v().seeking && v().readyState>=2 && v().currentTime>=113 && v().currentTime<127");
        await Js("el('B').click()");
        await WaitFor("score after break", bothScored + " && el('reviewTitle').textContent.includes('2 / 3')");
        await Js("el('exitReview').click();el('save').click()");
        await WaitForPrompt(() => File.Exists("saved17.json"));
        await WaitFor("save resumed game", "!el('confirmSave').hidden");
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("resumed game cleared", "!v() && !rallyDirty()");
        Console.WriteLine("PASS save manual end, rescan, clear and resume after a long break");
        await SelectFile("break.mp4");
        await WaitFor("later game source", breakReady);
        await Js("v().pause();v().currentTime=110.25");
        await WaitFor("later game position", "!v().seeking && v().readyState>=2 && v().currentTime===110.25");
        await ExpandScan();
        await WaitFor("start available", "el('startGame')?.offsetWidth>0 && !el('startGame').disabled");
        await Js("el('startGame').click()");
        const string laterStart = "el('insight').textContent.includes('本局起点 01:50.25') && el('clearStart')";
        await WaitFor("start set", laterStart + " && rallyDirty() && !el('fullScan').disabled");
        await Js("el('fullScan').click()");
        // TEST-291. The candidate label stays fixed while the player advances.
        await WaitFor("first after start", @"!el('reviewBox').hidden && el('reviewTitle').textContent.includes('1 / 3')
          && el('reviewAgain').textContent.includes('01:53.1 – ')
          && !el('A').disabled && !v().seeking && v().readyState>=2 && v().currentTime>=113 && v().currentTime<116");
        await Js("el('A').click()");
        const string nextBoundary = "el('reviewAgain').textContent.includes('02:17.1 – ')";
        await WaitFor("next after start", firstPoint + " && el('reviewTitle').textContent.includes('2 / 3') && " + nextBoundary);
        await Js("el('exitReview').click();el('save').click()");
        await WaitForPrompt(() => File.Exists("saved18.json"));
        string laterBook = File.ReadAllText("saved18.json");
        if (!laterBook.Contains("\"start\":110250") || !laterBook.Contains("\"start\":113100")) throw new InvalidDataException();
        await WaitFor("save later game", "!el('confirmSave').hidden");
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("later game cleared", "!v() && !rallyDirty()");
        await SelectFile("saved18.json", "bookFile");
        await WaitFor("restore later point", scoredOnce);
        await SelectFile("break.mp4");
        await WaitFor("restore later start", breakReady + " && " + laterStart + " && " + scoredOnce);
        // TEST-295. Use saved candidates before requesting another scan.
        await WaitFor("saved gaps collapsed", @"el('gapList')?.offsetWidth>0 && !el('gapList').open
          && !el('gapList').inert && !rallyDirty()");
        await Js("el('gapList').querySelector('summary').click()");
        await WaitFor("two saved gaps", @"el('gapList').open && el('gapRows').querySelectorAll('button').length===2
          && el('gapRows').querySelector('button').textContent.includes('02:17.1')");
        await Js("el('gapRows').querySelector('button').click()");
        await WaitFor("play saved gap", scoredOnce + @" && !rallyDirty() && !v().paused && !v().seeking
          && v().readyState>=2 && v().currentTime>=137.1 && v().currentTime<138.1");
        await Js("v().pause()");
        await WaitFor("saved point unchanged", scoredOnce + " && v().paused && !rallyDirty() && !el('fullScan').disabled");
        Console.WriteLine("PASS play first saved gap before rescan with no new point or edit");
        await Js("el('fullScan').click()");
        await WaitFor("two left after start", firstPoint + " && " + nextBoundary + @" && !el('reviewBox').hidden && el('reviewTitle').textContent.includes('1 / 2')
          && !el('A').disabled && !v().seeking && v().readyState>=2 && v().currentTime>=137 && v().currentTime<141 && !rallyDirty()");
        await Js("el('exitReview').click();el('reset').click()");
        await WaitFor("later game closed", "!v() && !rallyDirty()");
        Console.WriteLine("PASS 110.25 s start, 113.1 s point, reopen and rescan at 137.1 s");
        await SelectFile("valley.mp4");
        await WaitFor("pause source", "v()?.duration===40 && !el('fullScan').disabled");
        await Js("el('fullScan').click()");
        const string untouched = @"!rallyDirty() && !el('rows').querySelector('.game') && el('count').textContent==='已记 0 球'
          && el('home').textContent==='0' && el('away').textContent==='0'";
        const string wholeClip = singleClip + " && el('reviewAgain').textContent.includes('00:00 – 00:40') && " + untouched;
        await WaitFor("offer pause", wholeClip + @" && el('lookBreak')?.offsetWidth>0
          && el('lookBreak').textContent.includes('看停顿') && !el('lookBreak').disabled");
        await Js("el('lookBreak').click()");
        await WaitFor("pause without split", wholeClip + " && v().paused && v().currentTime===19");
        await Js("el('exitReview').click()");
        await WaitFor("pause removed", untouched + " && el('reviewBox').hidden && !el('lookBreak')");
        await Js("el('reset').click()");
        await WaitFor("pause source closed", "!v() && !rallyDirty()");
        Console.WriteLine("PASS pause at 19 s without splitting, scoring or modifying progress");
        await SelectFile("sideline.mp4");
        await WaitFor("sideline source", "v()?.duration===40 && !el('fullScan').disabled");
        await Js("el('fullScan').click()");
        await WaitFor("sideline first of two", untouched + @" && !el('reviewBox').hidden && el('reviewTitle').textContent.includes('1 / 2')
          && el('joinRally')?.offsetWidth>0 && !el('joinRally').disabled && el('joinRally').textContent.includes('与下一段合为一球')
          && !v().seeking && v().readyState>=2");
        await Js("el('joinRally').click()");
        await WaitFor("sideline joined once", singleClip + " && " + joinedPending + @" && rallyDirty()
          && el('reviewAgain').textContent.includes('00:00 – 00:40')");
        await Js("el('exitReview').click()");
        await WaitFor("sideline pending", joinedPending + @" && !el('undo').disabled && !el('issue').hidden
          && el('issue').textContent==='1 球待确认' && el('count').textContent==='已记 1 球'");
        await Js("el('undo').click()");
        await WaitFor("undo sideline join", @"!el('redo').disabled && el('issue').hidden && !el('rows').querySelector('.game')
          && el('count').textContent==='已记 0 球' && el('home').textContent==='0' && el('away').textContent==='0'");
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists("saved19.json"));
        await WaitFor("saved sideline", "!el('confirmSave').hidden");
        var decoder = new JavaScriptSerializer();
        var envelope = (System.Collections.Generic.Dictionary<string, object>)decoder.DeserializeObject(File.ReadAllText("saved19.json"));
        var sideBook = (System.Collections.Generic.Dictionary<string, object>)envelope["book"];
        var ranges = decoder.ConvertToType<int[][]>(sideBook["scanRanges"]);
        if (ranges.Length != 2 || ranges[0][0] != 0 || ranges[0][1] < 17000 || ranges[0][1] > 22000 ||
            ranges[0][1] != ranges[1][0] || ranges[1][1] != 40000) throw new InvalidDataException();
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("sideline cleared", "!v() && !rallyDirty()");
        Console.WriteLine("PASS sideline adjacent candidates, join one pending, undo at 0:0, cut ms " + ranges[0][1]);
        await SelectFile("pair.mp4");
        await WaitFor("pair source", "v()?.duration===24 && !el('fullScan').disabled");
        await Js("el('fullScan').click()");
        await WaitFor("pair in one clip", singleClip + " && " + untouched);
        await Js("el('selectBoard').click()");
        await WaitFor("pair board setup", "!el('boardCanvas').hidden");
        await DragBoardCorner("mousePressed", 34, 26);
        await DragBoardCorner("mouseMoved", 190, 86);
        await DragBoardCorner("mouseReleased", 190, 86);
        await WaitFor("pair board selected", "!el('boardLeft').disabled");
        await Js("el('boardLeft').click()");
        await WaitFor("pair board hint", untouched + @" && el('boardHint').querySelector('#boardBreak')?.offsetWidth>0
          && !el('boardBreak').disabled");
        await Js("el('boardBreak').click()");
        await WaitFor("pause between score changes", singleClip + " && " + untouched + @"
          && v().paused && v().currentTime>7 && v().currentTime<18 && !el('splitRally').disabled");
        await Js("el('splitRally').click()");
        await WaitFor("split pair into pending", choices + @"==='pending,pending' && el('reviewTitle').textContent.includes('1 / 2')
          && el('home').textContent==='0' && el('away').textContent==='0' && rallyDirty()");
        await Js("el('exitReview').click()");
        await WaitFor("pair unscored", "!el('undo').disabled && !el('issue').hidden && el('issue').textContent==='2 球待确认'");
        await Js("el('undo').click()");
        await WaitFor("undo pair split", @"!el('redo').disabled && el('issue').hidden && !el('rows').querySelector('.game')
          && el('count').textContent==='已记 0 球' && el('home').textContent==='0' && el('away').textContent==='0'");
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists("saved20.json"));
        await WaitFor("saved pair", "!el('confirmSave').hidden");
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("pair cleared", "!v() && !rallyDirty()");
        Console.WriteLine("PASS board pair, pause between changes, split two pending, undo at 0:0");
        // TEST-301. The original scan scored the first and third rallies, skipping the middle.
        await SelectFile("saved9.json", "bookFile");
        await WaitFor("restore first and third", bothScored);
        await SelectFile("full.mp4");
        await WaitFor("limit source", "v()?.duration===18 && !v().seeking && !el('undo').disabled");
        await Js("v().pause();v().currentTime=11.25");
        await WaitFor("limit frame", "v().currentTime===11.25 && !v().seeking && v().readyState>=2");
        await ExpandScan();
        await WaitFor("limit available", @"el('limitGame')?.offsetWidth>0 && !el('limitGame').disabled
          && el('limitGame').textContent.includes('本局到当前画面')");
        await Js("el('limitGame').click()");
        await WaitFor("protect third point", bothScored + " && !rallyDirty() && el('status').textContent.includes('已有记录')");
        await Js("el('undo').click()");
        await WaitFor("keep original first point", scoredOnce + " && v().currentTime===11.25 && !el('limitGame').disabled");
        await Js("el('limitGame').click()");
        const string limitedGame = scoredOnce + " && el('insight').textContent.includes('本局终点 00:11.25')";
        await WaitFor("limit before practice", limitedGame + " && !el('fullScan').disabled");
        await Js("el('fullScan').click()");
        await WaitFor("only middle rally", singleClip + " && " + firstPoint + @"
          && el('reviewAgain').textContent.includes('00:07.1 – 00:10.6')");
        await Js("el('exitReview').click()");
        await WaitFor("limit score unchanged", limitedGame + " && !el('save').disabled");
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists("saved21.json"));
        await WaitFor("saved limit", "!el('confirmSave').hidden");
        string limitedBook = File.ReadAllText("saved21.json");
        if (!limitedBook.Contains("\"type\":\"limit\",\"end\":11250") ||
            !limitedBook.Contains("\"scanRanges\":[[1100,4600],[7100,10600]]")) throw new InvalidDataException();
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("limited game cleared", "!v() && !rallyDirty()");
        await SelectFile("saved21.json", "bookFile");
        await WaitFor("reopen limited game", limitedGame + " && !rallyDirty() && !el('reset').disabled");
        await Js("el('reset').click()");
        await WaitFor("limited game closed", "!el('rows').querySelector('.game') && !rallyDirty()");
        Console.WriteLine("PASS limit protects recorded point, undo, rescan middle only, reopen at 1:0");
        // Keep the two skipped clips before the break, even after saving and reopening.
        await SelectFile("saved16.json", "bookFile");
        await WaitFor("restore point before skips", scoredOnce);
        await SelectFile("break.mp4");
        await WaitFor("reopen before skips", breakReady + " && " + manualEnd);
        await Js("el('clearEnd').click()");
        await WaitFor("clear earlier end", scoredOnce + " && !el('clearEnd')?.offsetWidth && !el('fullScan').disabled");
        await Js("el('fullScan').click()");
        await WaitFor("resume before skips", longBreak + " && el('reviewTitle').textContent.includes('1 / 3')");
        await Js("el('sameGame').click()");
        await WaitFor("skip first", "!el('pending').disabled && !v().seeking && v().readyState>=2 && v().currentTime>=113 && v().currentTime<127");
        await Js("el('pending').click()");
        await WaitFor("skip second", @"el('reviewTitle').textContent.includes('2 / 3') && !el('pending').disabled
          && !v().seeking && v().readyState>=2 && v().currentTime>=137 && v().currentTime<141");
        await Js("el('pending').click()");
        await WaitFor("end after skips", firstPoint + @" && el('reviewTitle').textContent.includes('3 / 3')
          && !el('repeatHint').inert && el('endGame')?.offsetWidth>0 && !el('endGame').disabled
          && el('A').disabled && el('B').disabled && !v().seeking && v().currentTime>=241 && v().currentTime<245
          && ['status','repeatHint'].some(id=>el(id).textContent.includes('02:20.6'))");
        await Js("el('endGame').click()");
        const string skippedEnd = scoredOnce + @" && el('insight').textContent.includes('本局终点 02:20.6')
          && el('insight').textContent.includes('2 段未核') && !el('gapList').hidden && !el('gapList').inert";
        const string keptGaps = skippedEnd + @" && el('gapList').open && el('gapRows').querySelectorAll('button').length===2
          && el('gapRows').querySelectorAll('button')[0].textContent.includes('01:53.1 – 02:06.6')
          && el('gapRows').querySelectorAll('button')[1].textContent.includes('02:17.1 – 02:20.6')";
        await WaitFor("two unreviewed before limit", skippedEnd);
        await Js("el('gapList').querySelector('summary').click()");
        await WaitFor("keep both skips", keptGaps);
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists("saved22.json"));
        await WaitFor("saved skipped end", "!el('confirmSave').hidden");
        if (!File.ReadAllText("saved22.json").Contains("\"type\":\"limit\",\"end\":140600")) throw new InvalidDataException();
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("skipped game cleared", "!v() && !rallyDirty()");
        await SelectFile("saved22.json", "bookFile");
        await WaitFor("restore skipped point", scoredOnce);
        await SelectFile("break.mp4");
        await WaitFor("restore end after skips", breakReady + " && " + skippedEnd);
        await Js("el('gapList').querySelector('summary').click()");
        await WaitFor("restore both skips without rescan", keptGaps + " && !rallyDirty()");
        // TEST-305. Continue on the current player without opening another source.
        await WaitFor("next game available", "el('nextGame')?.offsetWidth>0 && !el('nextGame').disabled && !v().seeking");
        await Js("window.previousPlayer=v();window.previousUrl=v().currentSrc;el('nextGame').click()");
        const string sameSource = "v()===window.previousPlayer && window.previousUrl && v().currentSrc===window.previousUrl";
        const string afterPrevious = "el('clearStart').hidden && el('fullScan').textContent.includes('02:20.6')";
        await WaitFor("fresh game on same player", sameSource + " && " + afterPrevious + @" && !el('fullScan').disabled
          && v().paused && !v().seeking && v().readyState>=2 && Math.abs(v().currentTime-140.6)<0.002
          && el('home').textContent==='0' && el('away').textContent==='0' && el('count').textContent==='已记 0 球'
          && !el('rows').querySelector('.game') && el('gapList').hidden && el('undo').disabled");
        await Js("el('fullScan').click()");
        await WaitFor("last rally only", sameSource + " && " + singleClip + @" && !el('B').disabled
          && el('reviewAgain').textContent.includes('04:01.1 – 04:04.6') && v().currentTime>=241 && v().currentTime<245");
        await Js("el('B').click()");
        const string secondGame = choices + @"==='B' && el('reviewBox').hidden && el('count').textContent==='已记 1 球'
          && el('home').textContent==='0' && el('away').textContent==='1' && el('gapList').hidden";
        await WaitFor("second game scored", secondGame + " && rallyDirty() && !el('save').disabled");
        await Js("delete window.previousPlayer;delete window.previousUrl;el('save').click()");
        await WaitForPrompt(() => File.Exists("saved23.json"));
        await WaitFor("saved second game", "!el('confirmSave').hidden");
        string secondBook = File.ReadAllText("saved23.json");
        if (!secondBook.Contains("\"previousEnd\":140600") ||
            !secondBook.Contains("\"scanRanges\":[[241100,244600]]")) throw new InvalidDataException();
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("second game closed", "!v() && !rallyDirty()");
        await SelectFile("saved23.json", "bookFile");
        await WaitFor("restore second point", secondGame);
        await SelectFile("break.mp4");
        await WaitFor("restore second game", breakReady + " && " + afterPrevious + " && " + secondGame + " && !rallyDirty()");
        await SelectFile("saved22.json", "bookFile");
        await WaitFor("return to previous game", breakReady + " && " + skippedEnd + " && !rallyDirty()");
        await Js("el('gapList').querySelector('summary').click()");
        await WaitFor("previous gaps intact", keptGaps + " && !rallyDirty()");
        Console.WriteLine("PASS next game reuses player and URL, reopen 0:1 and restore previous 1:0");
        await Js("el('reset').click()");
        await WaitFor("skipped game closed", "!v() && !rallyDirty()");
        Console.WriteLine("PASS end after two skips, reopen both gaps at 1:0 without rescan");
        await Js("window.events=[]");
        await SelectFile("offset.mp4");
        await WaitFor("aligned for continuation", "events.includes('align') && events.includes('ready') && !el('A').disabled");
        await ExpandScan();
        await Js("v().currentTime=1.5");
        await WaitFor("select aligned end", "v().currentTime===1.5 && !v().seeking && v().readyState>=2");
        await Js("el('limitGame').click();window.previousPlayer=v();window.previousUrl=v().currentSrc;window.events=[]");
        await WaitFor("continue after download", "el('nextGame').offsetWidth>0 && !el('nextGame').disabled");
        await Js("el('nextGame').click()");
        await WaitForPrompt(() => File.Exists("saved24.json"));
        await WaitFor("confirm and continue", "!el('confirmSave').hidden && el('confirmSave').textContent.includes('下一局') && rallyDirty()");
        await Js("el('confirmSave').click()");
        await WaitFor("reuse aligned preview", sameSource + @" && !v().seeking && el('undo').disabled && rallyDirty()
          && el('fullScan').textContent.includes('00:01.5') && !events.length");
        await Js("el('save').click()");
        await WaitForPrompt(() => File.Exists("saved25.json"));
        string continued = File.ReadAllText("saved25.json");
        if (!continued.Contains("对齐-") || !continued.Contains("\"previousEnd\":1500")) throw new InvalidDataException();
        await WaitFor("aligned saved", sameSource + " && !el('confirmSave').hidden && !events.length");
        await Js("delete window.previousPlayer;delete window.previousUrl;el('confirmSave').click();el('reset').click()");
        await WaitFor("aligned continuation closed", "!v() && !rallyDirty()");
        Console.WriteLine("PASS continued aligned preview, no new conversion, original binding preserved");
        await SelectFile("opening.mp4");
        await WaitFor("opening source", "v()?.duration===90 && !el('fullScan').disabled");
        await Js("el('fullScan').click()");
        await WaitFor("before opening break", untouched + @" && el('reviewTitle').textContent.includes('1 / 4')
          && !el('A').disabled && !v().seeking && v().readyState>=2 && v().currentTime>=1 && v().currentTime<5");
        await Js("el('A').click()");
        await WaitFor("opening break", firstPoint + @" && el('reviewTitle').textContent.includes('2 / 4')
          && el('A').disabled && el('B').disabled && !el('repeatHint').inert && el('endGame')?.offsetWidth>0
          && !el('endGame').disabled && !v().seeking && v().currentTime>=73 && v().currentTime<77");
        await Js("el('endGame').click()");
        await WaitFor("opening game finished", manualEnd + " && !el('nextGame').disabled && el('state').textContent.includes('进度未保存')");
        await Js("window.previousPlayer=v();window.previousUrl=v().currentSrc;el('nextGame').click()");
        await WaitForPrompt(() => File.Exists("saved26.json"));
        await WaitFor("save before opening", manualEnd + " && !el('confirmSave').hidden && !el('confirmSave').disabled");
        await Js("el('confirmSave').click()");
        const string openingEmpty = sameSource + @" && !el('rows').querySelector('.game') && el('count').textContent==='已记 0 球'
          && el('home').textContent==='0' && el('away').textContent==='0'";
        const string initialOpening = openingEmpty + " && el('undo').disabled && el('fullScan').textContent.includes('00:04.6')";
        await WaitFor("opening hint", initialOpening + @" && !v().seeking && !el('openingHint').hidden
          && ['previewOpening','acceptOpening','dismissOpening'].every(id=>el('openingHint').contains(el(id)) && el(id).offsetWidth>0 && !el(id).disabled)");
        await Js("el('previewOpening').click()");
        await WaitFor("preview without edit", initialOpening + @" && !v().paused && !v().seeking && v().readyState>=2
          && v().currentTime>=73.1 && v().currentTime<76.6 && !el('acceptOpening').disabled");
        await Js("v().pause();el('acceptOpening').click()");
        const string acceptedOpening = "el('openingHint').hidden && el('fullScan').textContent.includes('01:13.1')";
        await WaitFor("accept opening only", openingEmpty + " && " + acceptedOpening + " && !el('undo').disabled");
        await Js("el('undo').click()");
        await WaitFor("undo opening", initialOpening + " && !el('redo').disabled");
        await Js("el('redo').click()");
        await WaitFor("redo opening", openingEmpty + " && " + acceptedOpening + " && !el('fullScan').disabled");
        await Js("el('fullScan').click()");
        await WaitFor("opening rally", openingEmpty + @" && el('reviewTitle').textContent.includes('1 / 3')
          && !el('B').disabled && !v().seeking && v().readyState>=2 && v().currentTime>=73.1 && v().currentTime<76.6");
        await Js("el('B').click()");
        const string openingPoint = choices + "==='B' && el('home').textContent==='0' && el('away').textContent==='1'";
        await WaitFor("one opening point", openingPoint + " && el('reviewTitle').textContent.includes('2 / 3')");
        await Js("delete window.previousPlayer;delete window.previousUrl;el('exitReview').click();el('save').click()");
        await WaitForPrompt(() => File.Exists("saved27.json"));
        await WaitFor("saved opening point", "!el('confirmSave').hidden");
        string openingBook = File.ReadAllText("saved27.json");
        if (!openingBook.Contains("\"previousEnd\":4600") ||
            !openingBook.Contains("\"type\":\"begin\",\"start\":73100")) throw new InvalidDataException();
        await Js("el('confirmSave').click();el('reset').click()");
        await WaitFor("opening game cleared", "!v() && !rallyDirty()");
        await SelectFile("saved27.json", "bookFile");
        await WaitFor("restore opening point", openingPoint);
        await SelectFile("opening.mp4");
        await WaitFor("restore opening time", openingPoint + " && " + acceptedOpening + " && v()?.duration===90 && !v().seeking && !rallyDirty()");
        await Js("el('reset').click()");
        await WaitFor("opening closed", "!v() && !rallyDirty()");
        Console.WriteLine("PASS opening hint, preview, accept, undo, redo and reopen at 0:1");
        await CheckBoardUpdate("score.mp4", 500, 2000, 3500, "saved28.json");
        await CheckBoardUpdate("flash.mp4", 500, 2470, null, "saved29.json");
        await CheckBoardUpdate("single.mp4", 0, 16000, 7000, "saved30.json");
        Console.WriteLine("PASS late and early scoreboard evidence, flash refused, pending at 0:0");
        await CheckBoardUpdate("score.mp4", 5500, 8000, null, "saved31.json", expectDifference:true);
        Console.WriteLine("PASS score difference, opening evidence at 5.58 s, pending at 0:0");
        await SelectFile("seam.mp4");
        await WaitFor("seam video", "v()?.videoWidth===96 && !el('fullScan').disabled");
        await ExpandScan();
        await Js("el('scan').click()");
        await WaitFor("first scan", "el('scanNext') && document.querySelector('#clips .clip')");
        await Js("el('scanNext').click()");
        await WaitFor("one joined clip", @"document.querySelectorAll('#clips .clip').length===1
          && document.querySelector('#clips .clip button').textContent.includes('跨段回看') && !rallyDirty()");
        await Js("document.querySelector('#clips .clip button').click()");
        await WaitFor("joined playback", "!v().paused && !v().seeking && v().readyState>=2 && v().currentTime>=590 && v().currentTime<596");
        await Js("document.querySelector('#clips .accept').click()");
        await WaitFor("joined pending", "el('issue').textContent==='1 球待确认' && el('count').textContent==='已记 1 球'");
        await Js("document.querySelector('#clips .accept').click()");
        await WaitFor("duplicate refused", @"el('status').textContent.includes('重叠') && el('issue').textContent==='1 球待确认'
          && el('home').textContent==='0' && el('away').textContent==='0' && el('rows').querySelectorAll('select').length===1");
        Console.WriteLine("PASS joined playback, one pending rally and duplicate refused");
    }
}

internal static class LiteWindowTests
{
    [STAThread]
    static int Main(string[] args)
    {
        int exitCode = 1;
        Console.OutputEncoding = new UTF8Encoding(false);
        Application.EnableVisualStyles();
        using (var form = new LiteWindow(args[0]))
        {
            form.Shown += async (s,e) => {
                try { await form.Exercise(); exitCode = 0; }
                catch (Exception error) { Console.WriteLine(error.GetType().Name); }
                finally { form.Dispose(); Application.ExitThread(); }
            };
            Application.Run(form);
        }
        return exitCode;
    }
}
