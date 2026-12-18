// TEST-106a. Test-only entry point for the packaged WinForms class.
// No production test commands, no synthetic page, no user desktop input.
// The driver and a byte-identical core/SDK run in a fresh local directory.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;

internal static class PrivacyWindow
{
    static Form studio;
    static WebView2 view;
    static string stage = "startup";
    static int result = 1;

    static async Task WaitFor(string name, Func<bool> probe, int limit)
    {
        stage = name;
        var timer = Stopwatch.StartNew();
        while (!probe())
        {
            if (timer.ElapsedMilliseconds >= limit) throw new TimeoutException();
            await Task.Delay(40);
        }
    }

    static async Task Page(string name, string condition)
    {
        stage = name;
        var timer = Stopwatch.StartNew();
        while (timer.ElapsedMilliseconds < 12000)
        {
            if (view.CoreWebView2 != null && view.CoreWebView2.Source == "https://studio.invalid/")
            {
                string script = "(()=>{const el = id => document.getElementById(id);" +
                    "const active = id => el(id)?.getClientRects().length && !el(id).disabled;" +
                    "return Boolean(" + condition + ");})()";
                if (await view.ExecuteScriptAsync(script) == "true") return;
            }
            await Task.Delay(40);
        }
        throw new TimeoutException();
    }

    static Task Click(string id)
    {
        return Page(id, "active('" + id + "') && (el('" + id + "').click(),true)");
    }

    static async Task Confirm(bool agree)
    {
        await Click("privacyRelax");
        await WaitFor("native-prompt", () => Application.OpenForms["PrivacyConfirmation"] != null &&
                         Application.OpenForms["PrivacyConfirmation"].Visible, 6000);
        var dialog = Application.OpenForms["PrivacyConfirmation"];
        var cancel = (Button)dialog.Controls.Find("CancelPrivacy",true)[0];
        var accept = (Button)dialog.Controls.Find("RelaxPrivacy",true)[0];
        stage = "safe-default";
        if (dialog.Opacity != 0 || dialog.CancelButton != cancel ||
            cancel.DialogResult != DialogResult.Cancel || accept.DialogResult != DialogResult.Yes ||
            dialog.AcceptButton != cancel || dialog.ActiveControl != cancel)
            throw new InvalidOperationException();
        if (agree) accept.PerformClick();
        else cancel.PerformClick();
        await WaitFor("dismissed", () => Application.OpenForms["PrivacyConfirmation"] == null, 6000);
    }

    static async Task Exercise(bool writer)
    {
        const string enabled = "el('privacyLabel')?.textContent === '已开启'";
        const string relaxed = "el('privacyLabel')?.textContent === '已关闭'";
        await Page("load", "active('privacyMenu') && el('mode').textContent.includes('" +
                           (writer ? "可读写" : "只读") + "')");
        await Click("privacyMenu");
        await Page("panel","el('privacyDialog').open");
        if (writer)
        {
            await Page("default-on", enabled + " && active('privacyRelax')");
            await Confirm(false);
            await Page("cancelled", enabled + " && el('privacyNotice').textContent.includes('已取消')");
            await Confirm(true);
            await Page("confirmed",relaxed + " && active('privacyTighten')");
            var records = Directory.GetFiles("work/privacy","*.rlp");
            if (records.Length != 1) throw new InvalidOperationException();
            // Deny writes to *only* this new archive's preference while
            // keeping it readable. The GUI must distinguish protection
            // from a successful save and permit a retry after release.
            using (File.Open(records[0],FileMode.Open,FileAccess.Read,FileShare.Read))
            {
                await Click("privacyTighten");
                await Page("save-error","el('privacyLabel').textContent === '未同步'" +
                    " && active('privacyTighten') && !active('privacyRelax')");
            }
            await Click("privacyTighten");
            await Page("retried",enabled + " && active('privacyRelax')");
            await Confirm(true);
            await Page("relaxed-again",relaxed);
            // Observe an actual archive.status response. Merely finding
            // the initial count again would not establish a refresh.
            await Click("privacyClose");
            await view.ExecuteScriptAsync("window.chrome.webview.addEventListener('message'," +
                "event=>{if(event.data?.ok === true && event.data.result?.readOnly === false)" +
                "window.observedRefresh = true;});");
            await Click("refresh");
            await Page("refresh-relaxed","window.observedRefresh === true && " + relaxed);
            await Click("privacyMenu");
            await Page("refresh-reopened","el('privacyDialog').open && active('privacyTighten')");
            File.WriteAllText("relaxed.flag","1");
            await WaitFor("viewer-changed",() => File.Exists("tightened.flag"),30000);
            await Page("writer-observed",enabled + " && active('privacyRelax')");
            // Leave the native prompt open. The viewer must be able to
            // invalidate it even though the writer is in a modal message loop.
            await Click("privacyRelax");
            await WaitFor("second-prompt",() => Application.OpenForms["PrivacyConfirmation"] != null,6000);
            File.WriteAllText("confirming.flag","1");
            await WaitFor("viewer-revoked",() => File.Exists("revoked.flag"),15000);
            await WaitFor("prompt-withdrawn",() => Application.OpenForms["PrivacyConfirmation"] == null,6000);
            await Page("writer-still-on",enabled + " && active('privacyRelax')");
            await Confirm(true);
            await Page("exit-relaxed",relaxed);
        }
        else
        {
            await Page("viewer-observed",relaxed + " && active('privacyTighten') && !active('privacyRelax')");
            await Click("privacyTighten");
            await Page("viewer-tightened", enabled + " && !active('privacyRelax')");
            File.WriteAllText("tightened.flag","1");
            await WaitFor("writer-confirming",() => File.Exists("confirming.flag"),15000);
            await Page("viewer-can-revoke","active('privacyTighten') && !active('privacyRelax')");
            await Click("privacyTighten");
            await Page("viewer-revoked",enabled + " && !active('privacyRelax')");
            File.WriteAllText("revoked.flag","1");
        }
        await Click("privacyClose");
        await Page("closed","!el('privacyDialog').open && active('privacyMenu')");
    }

    static void Fail(Exception error)
    {
        result = 1;
        Console.Error.WriteLine(stage + " " + error.GetType().Name);
    }

    [STAThread]
    public static int Main(string[] args)
    {
        try
        {
            if (args.Length != 2 || (args[1] != "main" && args[1] != "viewer")) return 2;
            bool writer = args[1] == "main";
            if (!writer)
            {
                var timer = Stopwatch.StartNew();
                while (!File.Exists("relaxed.flag"))
                {
                    if (timer.ElapsedMilliseconds > 30000) return 3;
                    System.Threading.Thread.Sleep(40);
                }
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            var type = Assembly.LoadFrom(args[0]).GetType("StudioWindow", true);
            var parameters = new object[] {
                Directory.CreateDirectory("browser").FullName,
                Directory.CreateDirectory("work").FullName,false
            };
            using (studio = (Form)Activator.CreateInstance(type, BindingFlags.NonPublic | BindingFlags.Instance,
                                                          null,parameters,null))
            {
                studio.ShowInTaskbar = false;
                studio.Opacity = 0;
                view = (WebView2)studio.Controls[0];
                studio.Shown += async delegate {
                    try { await Exercise(writer); result = 0; }
                    catch (Exception error) { Fail(error); }
                    finally { studio.Close(); }
                };
                Application.ThreadException += (s,e) => { Fail(e.Exception); Application.Exit(); };
                Application.Run(studio);
            }
            if (result == 0) Console.WriteLine("PASS " + args[1]);
            else Console.Error.WriteLine("Stopped at " + stage);
            return result;
        }
        catch (Exception error) { Fail(error); return 1; }
    }
}
