// d10c desktop integration. No global keyboard/mouse events, screenshots on
// disk, application-side test hooks, alternate core or pre-populated answers.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;

internal static class Review
{
    [STAThread]
    public static int Main(string[] args)
    {
        if (AppDomain.CurrentDomain.IsDefaultAppDomain())
        {
            var setup = new AppDomainSetup { ApplicationBase = Path.GetDirectoryName(args[0]) };
            var domain = AppDomain.CreateDomain("Review", null, setup);
            return domain.ExecuteAssembly(Assembly.GetExecutingAssembly().Location, args);
        }
        return PlaybackWindow.RunReview(args);
    }
}

internal static partial class PlaybackWindow
{
    const string Request = "document.documentElement.dataset.qualityRequest";
    const string Idle = "enabled('findVideos') && !e('historyDialog').open && !e('sourceDialog').open";
    const string Restorer = "document.querySelector('#historyRows > li:last-child .historyRestore')";
    static readonly List<string> Dialogs = new List<string>();
    static readonly List<string> Commands = new List<string>();
    static readonly List<object> Results = new List<object>();
    static Form owner;
    static string mode, fingerprint;
    static bool muted;
    static int received;
    static readonly object logLock = new object();
    static StreamWriter progress;
    static string latest;
    static int recorded;

    // The modal loop may stop dispatching our continuations. Keep an
    // independent heartbeat, never reading controls off the WinForms thread.
    // Only fixed stage names, counts and enum states leave the harness.
    static void TraceReview(string note)
    {
        lock (logLock)
        {
            if (progress == null) return;
            string step = stage;
            if (!Regex.IsMatch(step, @"\A[A-Za-z0-9-]{1,52}\z")) step = "other";
            progress.WriteLine(Clock.ElapsedMilliseconds + " " + step + " " + note);
        }
    }

    static void Pulse()
    {
        var active = Form.ActiveForm;
        string name = active == null ? "none" : active == owner ? "studio" :
            active.Name == "QualityDialog" ? "review" : active.Name == "QualityExitConfirmation" ? "exit" : "other";
        string state = "active=" + name + " windows=" + Application.OpenForms.Count +
            " modal=" + (active != null && active.Modal) + " prompts=" + Dialogs.Count +
            " replies=" + Results.Count + " requests=" + Requests.Count + " responses=" + Responses.Count;
        if (latest != stage + state)
        {
            latest = stage + state;
            TraceReview(state);
        }
        while (recorded < QualityChecks.Count)
            TraceReview("pass " + QualityChecks[recorded++]);
    }

    static void ReviewFailure(Exception error)
    {
        TraceReview("failed " + error.GetBaseException().GetType().Name + " " + failedCode);
        Fail(error);
    }

    static void DismissPrompts()
    {
        foreach (Form f in Application.OpenForms.Cast<Form>().ToArray())
            if (f != owner && f.Owner == owner && f.Modal && f.Visible && !f.IsDisposed)
                f.DialogResult = DialogResult.Cancel;
    }

    [DllImport("user32.dll")]
    static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    static extern IntPtr GetActiveWindow();

    static bool InFront(Form window)
    {
        return window.Visible && window.IsHandleCreated && Form.ActiveForm == window &&
               GetForegroundWindow() == window.Handle;
    }

    // No activation requests. Compare handles locally without recording the
    // identity, title or content of any window outside this test.
    static void TraceWait(Form window, long milliseconds)
    {
        IntPtr foreground = GetForegroundWindow();
        TraceReview("waiting ms=" + milliseconds + " system=" +
            (foreground == window.Handle ? "own" : foreground == IntPtr.Zero ? "none" : "other") +
            " active=" + (Form.ActiveForm == window) + " thread=" + (GetActiveWindow() == window.Handle));
    }

    static async Task AwaitForeground()
    {
        stage = "foreground";
        string title = owner.Text;
        int last = 0;
        TraceReview("wait StudioWindow");
        var activation = Stopwatch.StartNew();
        try
        {
            while (activation.ElapsedMilliseconds < 16000)
            {
                if (InFront(owner))
                {
                    TraceReview("foreground-confirmed");
                    return;
                }
                long ms = activation.ElapsedMilliseconds;
                int left = 16 - (int)(ms / 1000);
                if (left != last)
                {
                    last = left;
                    owner.Text = title + " · 等待本窗口取得前台 · 剩余 " + left + " 秒";
                    TraceWait(owner, ms);
                }
                await Task.Delay(40);
            }
            TraceReview("owner-timeout");
            throw new TimeoutException();
        }
        finally { if (!owner.IsDisposed) owner.Text = title; }
    }

    [DllImport("user32.dll", EntryPoint="SendMessageW")]
    static extern IntPtr LocalKey(IntPtr target, int message, IntPtr key, IntPtr flags);

    static void Key(Button target, int message, long flags)
    {
        // Directly exercise only this modal control on our STA. Never route a
        // gesture through the system input queue or an arbitrary active window.
        var form = target.FindForm();
        Check(form != null && form.Owner == owner && form.Modal && InFront(form) &&
              target.IsHandleCreated && Control.FromHandle(target.Handle) == target && target.Focused);
        LocalKey(target.Handle, message, new IntPtr(32), new IntPtr(flags));
    }

    static void Revision(int version)
    {
        foreach (string part in new[] { "commits", "receipts" })
        {
            string folder = Path.Combine("work","archive",part);
            Check(Directory.GetFiles(folder).Length == version+1);
            for (int n = 0; n <= version; ++n)
                Check(File.Exists(Path.Combine(folder,n.ToString("D12")+".json")));
        }
    }

    static async Task AwaitCommands(int expected)
    {
        var timer = Stopwatch.StartNew();
        while (Commands.Count < expected && timer.ElapsedMilliseconds < 3000) await Task.Delay(25);
        Check(Commands.Count == expected);
    }

    static async Task<Form> WaitForPrompt(string name)
    {
        TraceReview("wait " + name);
        var watch = Stopwatch.StartNew();
        long last = -1;
        string blocked = "appearance";
        while (watch.ElapsedMilliseconds < 16000)
        {
            await Task.Delay(35);
            var prompt = Application.OpenForms.Cast<Form>().SingleOrDefault(f => f.Name == name);
            if (watch.ElapsedMilliseconds >= 16000) break;
            blocked = "appearance";
            if (prompt == null || !prompt.Visible || prompt.DialogResult != DialogResult.None) continue;
            Check(prompt.Modal && prompt.Owner == owner);
            blocked = "foreground";
            if (InFront(prompt))
            {
                // ActiveForm can be set before the posted Shown callback. Wait
                // for the real dialog to arm itself before sending any keys.
                if (name == "QualityDialog")
                {
                    var shown = (Stopwatch)prompt.GetType().GetField("shown",Private).GetValue(prompt);
                    if (!shown.IsRunning)
                    {
                        blocked = "shown";
                        TraceReview("waiting-shown");
                        continue;
                    }
                    TraceReview("prompt-shown");
                }
                Pulse();
                TraceReview("prompt-active");
                return prompt;
            }
            if (last != watch.ElapsedMilliseconds / 1000)
            {
                last = watch.ElapsedMilliseconds / 1000;
                TraceWait(prompt, watch.ElapsedMilliseconds);
            }
        }
        TraceReview("prompt-timeout " + blocked);
        throw new TimeoutException();
    }

    static async Task Dialog(string kind, int version, bool accept, params string[] fragments)
    {
        stage = "dialog-" + kind;
        Form prompt = await WaitForPrompt("QualityDialog");
        try
        {
            Revision(version);
            var cancel = (Button)prompt.Controls.Find("QualityCancel", true).Single();
            var confirm = (Button)prompt.Controls.Find("QualityConfirm", true).SingleOrDefault();
            var details = (TextBox)prompt.Controls.Find("QualityDetails", true).Single();
            Check(cancel.Focused && prompt.AcceptButton == cancel && prompt.CancelButton == cancel &&
                  details.ReadOnly && details.Visible && details.Multiline && details.WordWrap);
            string title = kind == "save" || kind == "stale" ? "确认保存新版" : kind == "restore" ? "确认恢复为新版" :
                kind == "saved" ? "确认完成" : kind == "absent" ? "取回原选择" : null;
            Check(title == null ? confirm == null : confirm != null && confirm.Enabled && confirm.Text == title);
            var extra = new[] { fingerprint.Substring(0,12) + "…" + fingerprint.Substring(56),
                "0 – 600000", "首帧 PTS 12000", "6 帧", "全场", "脚底", "远端球员", "抖动" };
            Check(extra.Concat(fragments).All(s => details.Text.Contains(s)));
            Check(!details.Text.Contains("private") && !details.Text.Contains(fingerprint));
            if (kind == "save" || kind == "stale" || kind == "restore" || kind == "unchanged")
            {
                Check(details.Text.Contains("first.mp4"));
                Check(window.GetField("playback", Private).GetValue(owner) == null);
            }
            if (kind == "absent")
            {
                var discard = (Button)prompt.Controls.Find("QualityDiscard",true).Single();
                Check(!discard.Enabled && !((CheckBox)prompt.Controls.Find("QualityAllowDiscard",true).Single()).Checked);
            }
            if (confirm != null)
            {
                TraceReview("negative-gestures");
                // Programmatic clicks, lone key releases and autorepeat must
                // never generate approval, even while the button has focus.
                Check(InFront(prompt) && confirm.Focus());
                confirm.PerformClick();
                Key(confirm, 0x101, 0xC0000001L);
                Key(confirm, 0x100, 0x40000001L);
                Key(confirm, 0x101, 0xC0000001L);
                Check(prompt.DialogResult == DialogResult.None);
                Revision(version);
            }
            if (accept)
            {
                Check(confirm != null);
                if (kind == "stale")
                {
                    TraceReview("stale-mutation");
                    // The comparison was valid when shown. Supersede only its
                    // draft generation before the actual keyboard confirmation.
                    Check(await Eval("const d=document.documentElement.dataset, parts=d.qualityRequest.split(':');" +
                        "parts[4]=String(+parts[4]+1);d.qualityRequest=parts.join(':');return true") == "true");
                }
                TraceReview("press");
                Key(confirm, 0x100, 1);
                Key(confirm, 0x101, 0xC0000001L);
                Check(prompt.DialogResult == DialogResult.Yes);
            }
            else
            {
                Check(InFront(prompt));
                cancel.PerformClick();
            }
            Dialogs.Add(kind + (accept ? ":yes" : ":cancel"));
            TraceReview("decision " + Dialogs.Last());
        }
        catch
        {
            if (!prompt.IsDisposed && prompt.Visible) prompt.DialogResult = DialogResult.Cancel;
            throw;
        }
    }

    static async Task Result(string state, bool pending, int version = 0, string hint = "")
    {
        ++received;
        string expected = "q.results.length===" + received +
            " && q.results.at(-1).state==='" + state + "' && q.results.at(-1).pending===" +
            (pending ? "true" : "false") + " && q.results.at(-1).hint==='" + hint + "'" +
            " && q.results.at(-1).seq===" + received + " && !e('qualityProgress').open && !" + Request;
        if (version != 0)
            expected += " && q.results.at(-1).version===" + version + " && q.results.at(-1).rev===" + version;
        await Expect("result-" + state, expected);
        string fields = await Eval("const d=q.results.at(-1);return [d.seq,d.rev,d.version,d.generation]");
        Results.Add(new { state, pending, hint, fields = Json.Deserialize<long[]>(fields) });
        TraceReview("result " + state + " " + pending + " " + hint + " " + fields);
    }

    static async Task SelectAction(string key, string action)
    {
        await Expect(action + "-" + key, "(()=>{const b=document.querySelector('[data-quality=" + key +
            "] [data-" + action + "]');if(!b||b.disabled||!b.getClientRects().length)return false;b.click();return true})()");
    }

    static async Task Clip(string name)
    {
        await Generate("sampleOpen", 0, 6);
        await Capture(name, 0, 0, 0, true);
        await Click("qualityOpen");
    }

    static async Task Preview(string choices, int motion)
    {
        int count = Commands.Count;
        Pulse();
        TraceReview("preview-start");
        await Expect("double-preview", "enabled('qualityPreview') && " +
            "(e('qualityPreview').click(),e('qualityPreview').click(),true)");
        TraceReview("preview-requested");
        await Expect("preview", "e('qualityProgress').open && !v && q.state==='closed' && " + Dirty);
        TraceReview("preview-closed");
        Check(Commands.Count == count + 1);
        string command = Commands.Last();
        Check(Regex.IsMatch(command, @"\Aquality\.preview:" + (received+1) +
            @":[1-9][0-9]*:[1-9][0-9]*:[1-9][0-9]*:" + choices + ":" + motion + @"\z"));
        Check(await Eval("return " + Request) == Json.Serialize(command));
        TraceReview("preview-bound");
    }

    static async Task First()
    {
        await Open("first.mp4");
        await Clip("draft");
        await Expect("post-invalid", @"(['quality.preview:1:3:2:1:keep,keep,keep,keep:0',
            'quality.preview:1:3:2:1:good,keep,keep,good:0','quality.restore:1:2:20',
            'quality.lookup:01','quality.confirm:1'].forEach(c=>chrome.webview.postMessage(c)),true)");
        await AwaitCommands(5);
        await QualityCheck("malformed", "v && q.results.length===0 && !e('qualityProgress').open && !" + Request);
        await QualityCheck("untouched", Clean + " && e('qualityPreview').disabled && e('qualityMotion').disabled");
        await SelectRating("court","good");
        await SelectRating("feet","adjust");
        await SelectAction("feet","undo");
        await QualityCheck("undo-feet", Choices + "==='good,unknown,unknown,unknown' && e('qualityPreview').disabled");
        await Click("qualityConfirm");
        await QualityCheck("before-confirm", Dirty + " && enabled('qualityPreview')");
        await Preview("good,keep,keep,keep",0);
        string old = Commands.Last();
        await Dialog("save",1,false,"尚无前版","看得清","未改");
        await Result("cancelled",false);
        await CheckCleared("cancelled");
        await QualityCheck("cancelled", Dirty + " && e('sourceDialog').open && e('qualitySaved').contains(document.activeElement)");
        Revision(1);
        await Expect("replay-preview", "(chrome.webview.postMessage(" + Json.Serialize(old) + "),true)");
        await AwaitCommands(7);
        Check(Commands.Last() == old && Commands.Count(c => c == old) == 2);
        await QualityCheck("replay", Dirty + " && !e('qualityProgress').open && enabled('sampleOpen')");
        Revision(1);
        await Clip("stale");
        await Click("qualityRestore");
        await Click("qualityConfirm");
        await Preview("good,keep,keep,keep",0);
        await Dialog("stale",1,true,"尚无前版","看得清","未改");
        await Result("failed",false,0,"stale");
        await CheckCleared("stale");
        await QualityCheck("stale-generation", Dirty + " && e('sourceDialog').open && enabled('sampleOpen')");
        Revision(1);
        await Clip("retry");
        await Click("qualityRestore");
        await QualityCheck("recheck", Choices + "==='good,unknown,unknown,unknown' && e('qualityMotion').disabled" +
            " && e('qualityPreview').disabled && enabled('qualityConfirm')");
        await Click("qualityReturn");
        await Motion(0);
        await SelectRating("shake","good");
        await Click("qualityConfirm");
        await QualityCheck("motion", "enabled('qualityPreview') && e('qualityMotion').checked");
        await Preview("good,keep,keep,good",1);
        Check(Int32.Parse(Commands.Last().Split(':')[4]) > Int32.Parse(old.Split(':')[4]));
        await Dialog("save",1,true,"尚无前版","稳定（本次确认）","未改");
        await Dialog("saved",2,true,"已保存","修订 2","本段现版");
        await Result("saved",false,2);
        await CheckCleared("saved");
        await QualityCheck("saved", Idle + " && " + Clean + " && document.activeElement===e('qualityNotice')" +
            " && e('qualityNotice').innerText.includes('已保存') && !enabled('qualityLookup')");
    }

    static async Task Withdraw()
    {
        await Open("first.mp4");
        await Clip("withdraw");
        await SelectAction("court","withdraw");
        await QualityCheck("withdraw", Dirty + " && " + Stamp + ".includes('撤回') && e('qualityPreview').disabled");
        await SelectAction("court","undo");
        await QualityCheck("undo-withdraw", Clean + " && e('qualityConfirm').disabled");
        await SelectAction("court","withdraw");
        await SelectRating("far","adjust");
        await Click("qualityConfirm");
        await QualityCheck("confirmed", "enabled('qualityPreview') && e('qualityMotion').disabled");
        await Preview("unknown,keep,adjust,keep",0);
        await Dialog("save",2,true,"主动撤回","稳定（来源修订 2）","沿用","需要调整");
        await Dialog("saved",3,false,"已保存","修订 3","主动撤回");
        await Result("saved",true,3);
        await CheckCleared("saved");
        await QualityCheck("pending", Idle + " && " + Clean + " && enabled('qualityLookup')");
    }

    static async Task HistoryPage(int count)
    {
        await Expect("history-open", "(()=>{const b=pick('first.mp4','.historyButton');" +
            "if(!b||b.disabled)return false;b.click();return true})()");
        await Expect("history-page","e('historyDialog').open && e('historyName').textContent==='first.mp4'" +
            " && e('historyRows').children.length===" + count + " && !v && " +
            "[...document.querySelectorAll('#historyRows .historyVersion')].every((b,i)=>b.innerText==='修订 '+(" +
            (count + 1) + "-i))");
    }

    static async Task Reader()
    {
        await QualityCheck("pending-reader", Clean + " && enabled('qualityLookup')");
        await Click("qualityLookup");
        await Dialog("reader",3,false,"已保存","修订 3","只读");
        await Result("saved",true,3);
        await QualityCheck("read-only", Idle + " && enabled('qualityLookup') && e('mode').dataset.access==='read'");
        await HistoryPage(2);
        await QualityCheck("no-restore","!document.querySelector('.historyRestore')");
        await Click("historyBack");
    }

    static async Task WithDraft(bool conflict)
    {
        await Open("first.mp4");
        await Clip("draft");
        await SelectRating("feet","adjust");
        await Click("qualityConfirm");
        await QualityCheck("new-draft", Dirty + " && e('qualityPreview').disabled");
        await Click("qualityReturn");
        await CloseSample();
        await Click("sourceBack");
        await Click("qualityKeep");
        await Click("qualityLookup");
        if (conflict)
        {
            await Dialog("absent",3,true,"尚未发布","看得清");
            await Result("failed",true,0,"conflict");
            Check(Commands.SequenceEqual(new[] { "quality.lookup:1", "quality.conflict:1" }));
            await QualityCheck("conflict", Dirty + " && enabled('qualityLookup') && e('qualityNotice').innerText.includes('草稿')");
            await ExitWithPrompt(true,true,true);
            await QualityCheck("conflict-stay", Idle + " && " + Dirty + " && enabled('qualityLookup')");
        }
        else
        {
            await Dialog("saved",3,true,"已保存","修订 3","主动撤回");
            await Result("saved",false,3);
            Check(Commands.SequenceEqual(new[] { "quality.lookup:1" }));
            await QualityCheck("old-receipt", Dirty + " && !enabled('qualityLookup')");
        }
        Revision(3);
        await Open("first.mp4");
        await Clip("kept");
        await Click("qualityRestore");
        await QualityCheck("draft-intact", Dirty + " && " + Choices + "==='unknown,adjust,unknown,unknown'" +
            " && e('qualityPreview').disabled && enabled('qualityConfirm')");
        await Click("qualityReturn");
        await CloseSample();
        await Click("sourceBack");
        await Click("qualityDrop");
        await Expect("discarded-draft", Idle + " && " + Clean);
    }

    static async Task SelectRestore(int index)
    {
        int count = Commands.Count;
        await Expect("choose-restore", "(()=>{const b=" + Restorer + ";" +
            "if(!b||b.disabled||!b.getClientRects().length)return false;b.focus();b.click();b.click();return true})()");
        await Expect("progress", "e('qualityProgress').open && !v");
        await AwaitCommands(count+1);
        Check(Regex.IsMatch(Commands.Last(),@"\Aquality\.restore:" +
            (received+1) + @":[1-9][0-9]*:" + index + @"\z"));
    }

    static async Task Restore()
    {
        await Click("qualityLookup");
        await Dialog("absent",3,true,"尚未发布","看得清");
        await Result("returned",false);
        Check(Commands.SequenceEqual(new[] { "quality.lookup:1", "quality.received:1" }));
        await QualityCheck("returned", Dirty + " && !enabled('qualityLookup') && e('qualityHint').innerText.includes('1')");
        await HistoryPage(2);
        await QualityCheck("versions","e('historyRows').firstElementChild.innerText.includes('已撤回') && !!" + Restorer);
        owner.ClientSize = new Size(480,600);
        view.ZoomFactor = 1.5;
        await QualityCheck("narrow","innerWidth<=325 && innerHeight<=405 && e('historyDialog').scrollWidth<=" +
            "e('historyDialog').clientWidth && (" + Restorer + ".focus(),document.activeElement===" + Restorer + ")");
        await SelectRestore(1);
        await Dialog("restore",3,false,"恢复目标","修订 2","本段现版","修订 3","来源修订 2");
        await Result("cancelled",false);
        await QualityCheck("cancel-restore",Dirty + " && e('historyDialog').open && document.activeElement===" + Restorer);
        Revision(3);
        await SelectRestore(1);
        await Dialog("restore",3,true,"恢复目标","修订 2","本段现版","修订 3","来源修订 2");
        await Dialog("saved",4,true,"已保存","修订 4","恢复目标","修订 2");
        await Result("saved",false,4);
        await QualityCheck("restored", Idle + " && " + Dirty + " && document.activeElement===e('qualityNotice')" +
            " && e('qualityNotice').innerText.includes('恢复')");
        await HistoryPage(3);
        await QualityCheck("history","e('historyRows').firstElementChild.innerText.includes('恢复自修订 2')" +
            " && e('historyRows').firstElementChild.innerText.includes('来源修订 2')");
        await SelectRestore(2);
        await Dialog("unchanged",4,false,"判断无变化","不追加");
        await Result("cancelled",false,0,"unchanged");
        await QualityCheck("unchanged", Dirty + " && e('historyDialog').open && !v");
        await Click("historyBack");
        Revision(4);
    }

    static async Task Exercise()
    {
        string access = mode == "read" ? "read" : "write";
        await Expect("opening","enabled('findVideos') && e('mode').dataset.access==='" + access + "'");
        view.CoreWebView2.IsMuted = true;
        Check(view.CoreWebView2.IsMuted);
        // A background process may not activate another app's foreground
        // window. Wait for this test window to become active before playback.
        // Do not inject system input, alter focus policy or waive the gate.
        await AwaitForeground();
        await Observe();
        await Expect("listen", @"(q.results=[],chrome.webview.addEventListener('message',({data:d})=>{
              if(d.type==='quality'&&d.seq>0)q.results.push(d)
            }),true)");
        view.CoreWebView2.WebMessageReceived += (s,e) => {
            string command = e.TryGetWebMessageAsString();
            if (e.Source != Origin || !view.CoreWebView2.IsMuted) failedCode = -3;
            if (command.StartsWith("quality.",StringComparison.Ordinal))
            {
                Commands.Add(command);
                string kind = command.Split(':')[0];
                TraceReview("command " + (Regex.IsMatch(kind,
                    @"\Aquality\.(preview|restore|lookup|received|conflict|cancel|confirm)\z") ? kind : "other"));
            }
        };
        if (mode != "save" && mode != "withdraw")
            await Expect("pending-start","enabled('qualityLookup') && e('qualityNotice').innerText.includes('待查')");
        switch (mode)
        {
            case "save": await First(); break;
            case "withdraw": await Withdraw(); break;
            case "read": await Reader(); break;
            case "lookup": case "conflict": await WithDraft(mode == "conflict"); break;
            case "restore": await Restore(); break;
            default: throw new InvalidDataException();
        }
        await Expect("settled", Idle + " && !" + Request + " && !v && q.results.length===" + received);
        muted = view.CoreWebView2.IsMuted;
        Check(failedCode == 0 && muted);
    }

    // Stop before a send. Publish the exact offline fixture with the shipped
    // writer while Python holds a genuine exclusive lease on this test archive.
    static void Prepare()
    {
        string archive = Console.ReadLine();
        byte[] bytes = Encoding.ASCII.GetBytes(Console.ReadLine()+"\n");
        Check(Regex.IsMatch(archive,@"\A[0-9a-f]{32}\z"));
        var type = window.Assembly.GetType("QualityPending",true);
        var values = new object[] { Path.GetFullPath("work"), archive, false };
        var pending = Activator.CreateInstance(type,Private,null,values,null);
        type.GetMethod("Publish", Private).Invoke(pending,new object[]{bytes,1});
        var original = (byte[])type.GetMethod("Read", Private).Invoke(pending,null);
        Check(original.SequenceEqual(bytes));
        Console.WriteLine("prepared");
    }

    static async Task ExitWithPrompt(bool pending, bool stay, bool both = false)
    {
        stage = "exit";
        Pulse();
        TraceReview("exit-request pending=" + pending + " stay=" + stay + " both=" + both);
        owner.Close();
        Form prompt = await WaitForPrompt("QualityExitConfirmation");
        try
        {
            var keep = (Button)prompt.Controls.Find("KeepQualityDrafts",true).Single();
            var drop = (Button)prompt.Controls.Find("DiscardQualityDrafts",true).Single();
            string label = prompt.Controls.OfType<TableLayoutPanel>().Single().Controls.OfType<Label>().Single().Text;
            Check(prompt.CancelButton == keep && prompt.AcceptButton == keep && !view.Enabled);
            Check(label.Contains("待查") == pending);
            if (pending) Check(label.Contains("保留"));
            if (pending && !both) Check(!label.Contains("丢失") && drop.Text == "保留待查并退出");
            else Check(label.Contains("尚未保存") && label.Contains("丢失") && drop.Text == "放弃并退出");
            Check(InFront(prompt));
            (stay ? keep : drop).PerformClick();
            TraceReview("exit-verified");
        }
        catch
        {
            if (!prompt.IsDisposed && prompt.Visible) prompt.DialogResult = DialogResult.Cancel;
            throw;
        }
        if (stay)
        {
            await Task.Delay(80);
            Check(!owner.IsDisposed && owner.Visible && view.Enabled);
        }
    }

    static async Task TestAndClose()
    {
        try
        {
            await Exercise();
            Pulse();
            TraceReview("exercise-finished");
            bool pending = mode == "withdraw" || mode == "read" || mode == "conflict";
            if (pending || mode == "restore")
            {
                await ExitWithPrompt(pending,true);
                await Expect("exit-stay",Idle + (pending ? " && enabled('qualityLookup')" : " && " + Dirty));
                await ExitWithPrompt(pending,false);
                passed = true;
            }
            else
            {
                passed = true;
                owner.Close();
            }
        }
        catch (Exception ex) { ReviewFailure(ex); }
        if (!passed)
        {
            DismissPrompts();
            await Task.WhenAny(ReviewDiagnostics(),Task.Delay(1800));
            TraceReview("failure-dispose");
            DismissPrompts();
            if (!owner.IsDisposed) owner.Dispose();
            Application.ExitThread();
        }
    }

    static async Task ReviewDiagnostics()
    {
        await Diagnose();
        try
        {
            string values = await Eval(@"return [!!e('qualityProgress')?.open,!!e('sourceDialog')?.open,
                    !!e('historyDialog')?.open,!!e('qualityPreview')?.disabled,!!e('qualityLookup')?.hidden,
                    document.documentElement.dataset.qualityDirty==='true',q.results.map(d=>[d.seq,
                    ['saved','failed','cancelled','pending','returned'].indexOf(d.state),
                    ['','archive','busy','stale','invalid','expired','conflict','unchanged'].indexOf(d.hint),
                    d.pending,d.rev,d.version,d.generation])]");
            Console.Error.WriteLine("review " + values);
        }
        catch (Exception) { Console.Error.WriteLine("review unavailable"); }
    }

    internal static int RunReview(string[] args)
    {
        try
        {
            window = Assembly.LoadFrom(args[0]).GetType("StudioWindow",true);
            mode = args[1];
            fingerprint = args[2];
            Check(Regex.IsMatch(fingerprint,@"\A[a-f0-9]{64}\z"));
            if (mode == "prepare") { Prepare(); return 0; }
            Check(Regex.IsMatch(mode,@"\A(save|withdraw|read|lookup|conflict|restore)\z"));
            progress = new StreamWriter(new FileStream("steps-" + mode + ".log",FileMode.CreateNew,FileAccess.Write,
                FileShare.Read),Encoding.ASCII) { AutoFlush = true };
            TraceReview("start " + mode);
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            calibration = Json.Deserialize<int[][][]>(Console.ReadLine());
            using (var heartbeat = new System.Threading.Timer(_ => TraceReview("heartbeat"),null,1000,1000))
            using (var timer = new Timer { Interval = 200 })
            using (owner = Create("profile-"+mode))
            {
                owner.ShowInTaskbar = true;
                owner.Text = "羽迹 · 核对窗口自测 · " + mode + " · " + new DirectoryInfo(".").Name;
                view = (WebView2)owner.Controls[0];
                timer.Tick += delegate { Pulse(); };
                timer.Start();
                owner.Shown += async delegate { await TestAndClose(); };
                Application.ThreadException += (s,e) => {
                    ReviewFailure(e.Exception);
                    DismissPrompts();
                    Application.ExitThread();
                };
                Application.Run(owner);
                timer.Stop();
                TraceReview("application-exit " + passed);
            }
            Console.WriteLine(Json.Serialize(new {
                passed, mode, muted, failures = Failures, checks = QualityChecks, dialogs = Dialogs,
                results = Results, requests = Requests, responses = Responses, cleared = Cleared,
                residual = Residual, captures = Captures, courtErrors = CourtErrors
            }));
            return passed && Failures.Count == 0 ? 0 : 1;
        }
        catch (Exception ex) { ReviewFailure(ex); return 1; }
        finally
        {
            lock (logLock)
            {
                if (progress != null) progress.Dispose();
                progress = null;
            }
        }
    }
}
