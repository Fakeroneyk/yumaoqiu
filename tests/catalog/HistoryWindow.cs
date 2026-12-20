// The selected bundle supplies StudioWindow, its renderer, and the private core.
// LateReply and Handoff temporarily delay delivery of real core responses.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal static class HistoryWindow
{
    const BindingFlags Private = BindingFlags.NonPublic | BindingFlags.Instance;
    const string Origin = "https://studio.invalid/";
    const string Helpers = @"(()=>{
        const e=id=>document.getElementById(id), list=s=>Array.from(document.querySelectorAll(s)),
              d=e('historyDialog'), body=d.querySelector('.panel-body'), active=document.activeElement,
              rows=list('#historyRows > li'), openers=list('#recordings .historyButton'),
              status=e('historyStatus').innerText, version=i=>rows[i].querySelector('.historyVersions'),
              visible=x=>!!(x && x.getClientRects().length), enabled=x=>visible(x) && !x.disabled,
              click=x=>{if(!enabled(x)) return false;
                x.scrollIntoView({block:'center',behavior:'instant'}); x.focus(); x.click(); return true},
              within=x=>{const r=x.getBoundingClientRect(); return visible(x) &&
                r.left>=0 && r.top>=0 && r.right<=innerWidth && r.bottom<=innerHeight},
              page=(hi,lo,filtered,newer,older)=>d.open && rows.length===hi-lo+1 &&
                rows.every((r,i)=>r.querySelector('.historyVersion').innerText==='修订 '+(hi-i)) &&
                enabled(e('historyAll'))===filtered && enabled(e('historyNewer'))===newer &&
                enabled(e('historyOlder'))===older && enabled(e('historyBack')) &&
                list('#historyRows .history-latest').length===Number(filtered && !newer),
              empty=d.open && !rows.length && !enabled(e('historyAll')) && !enabled(e('historyOlder')) &&
                !enabled(e('historyNewer')) && enabled(e('historyBack')),
              answers=i=>Array.from(rows[i].querySelectorAll('.history-result'),v=>v.dataset.answer).join('|');
        return Boolean(";
    const string Head = "page(26,7,false,false,true) && e('historyRange').innerText==='1–20 / 共 24 条'";
    const string Tail = "page(6,3,false,true,false) && e('historyRange').innerText==='21–24 / 共 24 条'";
    static string stage = "load";
    static WebView2 view;
    static int result = 1, finds, histories;
    static bool unexpected;
    static string[] hashes;

    static async Task Expect(string name, string condition)
    {
        stage = name;
        var timer = Stopwatch.StartNew();
        while (timer.ElapsedMilliseconds < 20000)
        {
            if (unexpected) throw new InvalidOperationException();
            if (view.CoreWebView2 != null && view.CoreWebView2.Source == Origin &&
                await view.ExecuteScriptAsync(Helpers + condition + ");})()") == "true") return;
            await Task.Delay(50);
        }
        string state = await view.ExecuteScriptAsync(
            "(()=>{const e=id=>document.getElementById(id),b=Array.from(document.querySelectorAll('#recordings .historyButton'));" +
            "return [innerWidth,innerHeight,document.querySelectorAll('#historyRows>li').length," +
            "Number(e('mode').dataset.access==='read'),Number(e('mode').dataset.access==='write')," +
            "Number(e('count').textContent==='2 段'),b.length,Number(b.every(x=>x.getClientRects().length&&!x.disabled))," +
            "Number(e('privacyLabel').textContent==='已开启'),Number(e('importPick').disabled)].join(' ')})()");
        if (Regex.IsMatch(state, "^\"[0-9 ]{1,40}\"$")) Console.Error.WriteLine("viewport-rows " + state.Trim('"'));
        throw new TimeoutException();
    }

    static Task Click(string id)
    {
        return Expect(id, "click(e('" + id + "'))");
    }

    static async Task Open(int index)
    {
        string fp = hashes[1-index];
        string digest = "SHA-256  " + fp.Substring(0,6) + "…" + fp.Substring(58);
        await Expect("open-" + index, "!d.open && click(openers[" + index + "])");
        await Expect("identity-" + index, "d.open && e('historyDigest').textContent==='" + digest +
            "' && e('historyName').textContent===list('#recordings .filename')[" + index +
            "].textContent && e('historyName').textContent.length>80 && !d.innerText.includes('private')" +
            " && !d.querySelector('input,textarea,select,video,audio,form') && e('historyScope').innerText.includes('只读')");
    }

    static async Task Close(int index, bool escape)
    {
        if (escape)
        {
            // Route real key events only to this WebView. Never use global SendKeys.
            stage = "escape";
            foreach (var type in new[] { "rawKeyDown", "keyUp" })
                await view.CoreWebView2.CallDevToolsProtocolMethodAsync("Input.dispatchKeyEvent",
                    "{\"type\":\"" + type + "\",\"key\":\"Escape\",\"code\":\"Escape\",\"windowsVirtualKeyCode\":27}");
        }
        else await Click("historyBack");
        await Expect("focus-" + index, "!d.open && active===openers[" + index + "]");
    }

    static async Task Browse(Form studio)
    {
        await Open(0);
        await Expect("initial", Head + " && !e('historyUnits').hidden && e('historyUnits').innerText.includes('未关联')" +
            " && rows[0].innerText.includes('9007199254740993') && rows[0].innerText.includes('9007199254800993')" +
            " && rows[0].innerText.includes('-120') && answers(0)==='good|unknown|good|good'" +
            " && rows[0].innerText.includes('前版 25') && rows[0].querySelectorAll('dd')[3].innerText.includes('沿用修订 3')" +
            " && rows[1].innerText.includes('恢复自修订 3') && rows[1].innerText.includes('来源修订 3')" +
            " && Array.from(rows[1].querySelectorAll('.history-result'),x=>x.innerText).join('|')==='看得清|待核|需要调整|稳定'" +
            " && answers(1)==='good|unknown|adjust|good' && answers(2)==='unknown|good|adjust|good'" +
            " && rows[2].innerText.includes('已撤回')");
        if (finds != 1 || histories != 1) throw new InvalidOperationException();
        // Exercise the real WebView zoom and narrow form together. Check scrolling
        // and usable controls while the long name is expanded.
        studio.ClientSize = new Size(480, 600);
        view.ZoomFactor = 1.5;
        await Expect("narrow-name", "innerWidth<=325 && innerHeight<=405 && click(e('historyFile').querySelector('summary'))");
        await Expect("narrow", "e('historyFile').open && within(d) && within(e('historyBack')) && within(e('historyOlder'))" +
            " && body.clientHeight>0 && body.scrollHeight>body.clientHeight && body.scrollWidth<=body.clientWidth" +
            " && d.scrollWidth<=d.clientWidth && (version(19).focus(),true)");
        await Expect("scroll", "active===version(19) && body.scrollTop>0 && within(version(19))");
        await Click("historyOlder");
        await Expect("older", Tail + " && rows[0].innerText.includes('1 帧') && rows[1].innerText.includes('主流 1')" +
            " && rows[2].innerText.includes('9007199254740992')" +
            " && rows[3].innerText.includes('9007199254740993') && rows[3].innerText.includes('当时确认 · 修订 3')");
        await Expect("select", "click(version(3))");
        await Expect("filtered", "page(26,7,true,false,true) && within(e('historyAll'))" +
            " && e('historyRange').innerText==='1–20 / 共 21 条'");
        await Click("historyOlder");
        await Expect("filtered-tail", "page(3,3,true,true,false) && answers(0)==='good|unknown|adjust|good'");
        await Click("historyNewer");
        await Expect("filtered-head", "page(26,7,true,false,true)");
        await Click("historyAll");
        await Expect("return", Tail + " && active===version(3) && within(active)");
        for (int i = 0; i < 3; ++i)
        {
            // The single-frame, distinct stream and one-tick neighbor must
            // each return just the selected revision.
            int v = 6 - i;
            await Expect("select-" + v, "click(version(" + i + "))");
            await Expect("single-" + v, "page(" + v + "," + v + ",true,false,false)");
            await Click("historyAll");
            await Expect("return-" + v, Tail + " && active===version(" + i + ")");
        }
        await Click("historyNewer");
        await Expect("newer", Head);
        await Close(0, true);
        await Open(1);
        await Expect("empty", "empty && status.includes('暂无') && !status.includes('不支持')");
        await Close(1, false);
    }

    static Delegate original;
    static readonly ManualResetEventSlim held = new ManualResetEventSlim(false);
    static readonly ManualResetEventSlim release = new ManualResetEventSlim(false);
    static int calls;

    static R Hold<S,C,R>(S status, string fingerprint, C clip, int offset)
    {
        R reply = (R)original.DynamicInvoke(status, fingerprint, clip, offset);
        Interlocked.Increment(ref calls);
        held.Set();
        if (!release.Wait(30000)) throw new TimeoutException();
        return reply;
    }

    static async Task LateReply(Form studio)
    {
        stage = "hold";
        object controller = studio.GetType().GetField("imports", Private).GetValue(studio);
        var type = controller.GetType();
        var field = type.GetField("readHistory", Private);
        var busy = type.GetProperty("Busy", Private);
        original = (Delegate)field.GetValue(controller);
        var types = field.FieldType.GetGenericArguments();
        var hook = typeof(HistoryWindow).GetMethod("Hold", BindingFlags.NonPublic | BindingFlags.Static)
            .MakeGenericMethod(types[0], types[2], types[4]);
        field.SetValue(controller, Delegate.CreateDelegate(field.FieldType, hook));
        try
        {
            await Open(0);
            var timer = Stopwatch.StartNew();
            while (!held.IsSet && timer.ElapsedMilliseconds < 8000) await Task.Delay(20);
            if (!held.IsSet) throw new TimeoutException();
            await Close(0, false);
            await Open(1);
            const string conflict = "empty && status.includes('无法') && status.includes('忙')";
            await Expect("busy", conflict);
            release.Set();
            timer.Restart();
            while ((bool)busy.GetValue(controller) && timer.ElapsedMilliseconds < 5000) await Task.Delay(20);
            if ((bool)busy.GetValue(controller) || calls != 1) throw new InvalidOperationException();
            await Expect("drained", conflict);
        }
        finally
        {
            release.Set();
            field.SetValue(controller, original);
        }
        await Close(1, false);
        await Open(1);
        await Expect("retry", "empty && status.includes('暂无')");
        await Close(1, false);
        await Open(0);
        await Expect("readonly-offline", Head);
        await Close(0, true);
    }

    // The core performs the real close. Delay only delivery of its reply to
    // the sample controller, exposing the exact teardown/next-query race.
    static R HoldClose<Q,R>(Q request)
    {
        string command = (string)request.GetType().GetField("Command", Private).GetValue(request);
        R reply = (R)original.DynamicInvoke(request);
        if (command == "close")
        {
            Interlocked.Increment(ref calls);
            held.Set();
            if (!release.Wait(12000)) throw new TimeoutException();
        }
        return reply;
    }

    static async Task Handoff(Form studio)
    {
        var web = view.CoreWebView2;
        web.IsMuted = true;
        if (!web.IsMuted) throw new InvalidOperationException();
        await Expect("inspect", "click(list('#recordings .inspectButton')[1])");
        await Expect("sample", "e('sourceDialog').open && !e('inspectResult').hidden && click(e('sampleOpen'))");
        await Expect("frame", "enabled(e('samplePlay')) && e('sampleVideo').readyState>=2" +
            " && e('samplePts').textContent==='0' && enabled(e('sourceBack'))");
        if (!web.IsMuted || histories != 0) throw new InvalidOperationException();

        object owner = studio.GetType().GetField("playback", Private).GetValue(studio);
        var waiting = studio.GetType().GetField("afterPlayback", Private);
        var field = owner.GetType().GetField("exchange", Private);
        original = (Delegate)field.GetValue(owner);
        var types = field.FieldType.GetGenericArguments();
        var hook = typeof(HistoryWindow).GetMethod("HoldClose", BindingFlags.NonPublic | BindingFlags.Static)
            .MakeGenericMethod(types);
        field.SetValue(owner, Delegate.CreateDelegate(field.FieldType, hook));
        try
        {
            await Click("sourceBack");
            stage = "closing";
            var timer = Stopwatch.StartNew();
            while (!held.IsSet && timer.ElapsedMilliseconds < 4500) await Task.Delay(20);
            if (!held.IsSet || calls != 1) throw new TimeoutException();
            await Open(0);
            stage = "queued";
            while (waiting.GetValue(studio) == null && timer.ElapsedMilliseconds < 6000) await Task.Delay(20);
            string command = (string)waiting.GetValue(studio);
            if (command == null || !command.StartsWith("library.history:", StringComparison.Ordinal) ||
                !web.IsMuted || histories != 1) throw new InvalidOperationException();
            await Expect("no-stale-media", "empty && status.includes('正在读取') && !e('sampleVideo')");
        }
        finally
        {
            release.Set();
            field.SetValue(owner, original);
        }
        await Expect("released", Head + " && !e('sampleVideo') && !e('sourceDialog').open");
        if (waiting.GetValue(studio) != null || histories != 1 || !web.IsMuted)
            throw new InvalidOperationException();
        await Close(0, true);
    }

    static async Task Check(Form studio, string mode)
    {
        string access = mode == "read" ? "read" : "write";
        // The read-only fixture holds an archive lease without a desktop
        // privacy owner. Local protection must stay on and report lost sync.
        string protection = mode == "read"
            ? "e('privacyMenu').dataset.state==='error' && e('privacyLabel').textContent==='未同步'" +
              " && e('privacyState').textContent==='本窗口保护已开启，设置未同步'"
            : "e('privacyMenu').dataset.state==='on' && e('privacyLabel').textContent==='已开启'";
        await Expect("ready", "e('mode').dataset.access==='" + access + "' && e('count').textContent==='2 段'" +
            " && openers.length===2 && openers.every(enabled) && " + protection +
            " && enabled(e('importPick'))===" + (access == "read" ? "false" : "true"));
        var web = view.CoreWebView2;
        web.WebResourceRequested += (s,e) => {
            if (e.ResourceContext == CoreWebView2WebResourceContext.Media ||
                e.Request.Uri.StartsWith(Origin + "sample/", StringComparison.Ordinal))
            {
                if (mode != "handoff" || !web.IsMuted || histories != 0 ||
                    !e.Request.Uri.StartsWith(Origin + "sample/", StringComparison.Ordinal)) unexpected = true;
            }
        };
        web.WebMessageReceived += (s,e) => {
            var command = e.TryGetWebMessageAsString();
            if (e.Source != Origin) unexpected = true;
            if (command.StartsWith("library.find:", StringComparison.Ordinal)) ++finds;
            else if (command.StartsWith("library.history:", StringComparison.Ordinal)) ++histories;
            else if (mode == "handoff" && histories == 0 &&
                     Regex.IsMatch(command, @"\Alibrary\.(inspect|sample|frame|release|dismiss):")) return;
            else if (command.StartsWith("library.", StringComparison.Ordinal) &&
                     !Regex.IsMatch(command, @"\Alibrary\.(versions|older|newer|all):")) unexpected = true;
        };
        if (mode == "write") await Browse(studio);
        else if (mode == "read") await LateReply(studio);
        else if (mode == "handoff") await Handoff(studio);
        else
        {
            await Open(0);
            await Expect("unsupported", "empty && status.includes('不支持') && !status.includes('暂无')");
            await Close(0, false);
        }
        stage = "commands";
        if (unexpected || finds == 0 || histories == 0) throw new InvalidOperationException();
    }

    static void Fail(Exception ex)
    {
        Console.Error.WriteLine(stage + " " + ex.GetBaseException().GetType().Name);
        result = 1;
    }

    [STAThread]
    public static int Main(string[] args)
    {
        try
        {
            if (AppDomain.CurrentDomain.IsDefaultAppDomain())
            {
                var setup = new AppDomainSetup { ApplicationBase = Path.GetDirectoryName(args[0]) };
                var domain = AppDomain.CreateDomain("History", null, setup);
                return domain.ExecuteAssembly(Assembly.GetExecutingAssembly().Location, args);
            }
            string mode = args[1];
            if (!Regex.IsMatch(mode, @"\A(write|read|labels|legacy|handoff)\z")) throw new ArgumentException();
            hashes = new[] { args[2], args[3] };
            foreach (var fp in hashes)
                if (!Regex.IsMatch(fp, @"\A[a-f0-9]{64}\z")) throw new ArgumentException();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            var window = Assembly.LoadFrom(args[0]).GetType("StudioWindow", true);
            var values = new object[] { Directory.CreateDirectory("profile-" + mode).FullName,
                                       Path.GetFullPath(mode == "read" || mode == "handoff" ? "write" : mode), false };
            using (var studio = (Form)Activator.CreateInstance(window, Private, null, values, null))
            {
                studio.ShowInTaskbar = false;
                studio.Opacity = 0;
                view = (WebView2)studio.Controls[0];
                studio.Shown += async delegate {
                    try { await Check(studio, mode); result = 0; }
                    catch (Exception ex) { Fail(ex); }
                    finally { studio.Close(); }
                };
                Application.ThreadException += (s,e) => { Fail(e.Exception); Application.Exit(); };
                Application.Run(studio);
            }
            if (result == 0) Console.WriteLine("PASS " + mode);
            else Console.Error.WriteLine("stopped " + stage);
            return result;
        }
        catch (Exception ex) { Fail(ex); return 1; }
    }
}
