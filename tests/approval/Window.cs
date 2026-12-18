using System;
using System.Diagnostics;
using System.Reflection;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;

// Uses only our own hidden test window and its modal child. No desktop input or screenshots.
internal static class Window
{
    static void Check(bool ok, string name) { Fixture.Check(ok, name); }

    static Control Field(Form prompt, string name)
    {
        var items = prompt.Controls.Find(name, true);
        Check(items.Length == 1 && items[0].Visible, name);
        return items[0];
    }

    static void CheckField(Form prompt, string name, string content)
    {
        var box = Field(prompt, name) as TextBox;
        Check(box != null && box.ReadOnly && box.Text == content && box.Multiline && box.WordWrap,
              "read-only " + name);
    }

    static async Task TestPrompt(Form owner, string mode)
    {
        var policy = new PrivacyPolicy();
        var request = Fixture.Request("https://coach.invalid/" + new string('a',62) +
                      "/" + new string('b',62) + "/" + new string('c',62), new string('M',101));
        using (var broker = new ApprovalBroker(policy))
        using (var timer = new Timer { Interval = 25 })
        {
            var id = broker.Preview(request);
            int backgroundReads = 0;
            policy.Inspect = () => { if (owner.InvokeRequired) backgroundReads++; };
            Exception error = null;
            bool seen = false;
            long clicked = 0;
            timer.Tick += delegate {
                var dialog = Application.OpenForms["ApprovalConfirmation"];
                if (dialog == null || !dialog.Visible) return;
                timer.Stop();
                try
                {
                    seen = true;
                    Check(dialog.Modal && dialog.Opacity == 0 && !dialog.ShowInTaskbar, "owned hidden modal");
                    Check(dialog.AcceptButton == dialog.CancelButton &&
                          dialog.CancelButton.DialogResult == DialogResult.Cancel, "cancel by default");
                    Check(dialog.ActiveControl == (Control)dialog.CancelButton, "initial focus");
                    Check(Field(dialog,"Purpose").Text.Contains(request.Purpose), "actual purpose");
                    CheckField(dialog, "Endpoint", request.Endpoint);
                    CheckField(dialog, "Model", request.Model);
                    CheckField(dialog, "Summary", request.Summary);
                    var tabs = (TabControl)Field(dialog, "PreviewTabs");
                    tabs.SelectedIndex = 1;
                    CheckField(dialog, "Body", new UTF8Encoding(false, true).GetString(request.CopyBody()));
                    tabs.SelectedIndex = 0;
                    string warning = Field(dialog,"Risk").Text;
                    Check(warning.Contains("收费") && warning.Contains("撤回"), "cost and recall");
                    var approve = (Button)Field(dialog,"AllowOnce");
                    if (mode == "enter" || mode == "escape")
                    {
                        var key = typeof(Form).GetMethod("ProcessDialogKey",
                            BindingFlags.Instance | BindingFlags.NonPublic);
                        Check((bool)key.Invoke(dialog, new object[] {
                            mode == "enter" ? Keys.Enter : Keys.Escape }), mode);
                    }
                    else if (mode == "close") dialog.Close();
                    else if (mode == "cancel") dialog.CancelButton.PerformClick();
                    else if (mode == "revoke") broker.Cancel();
                    else
                    {
                        if (mode == "policy") policy.Generation++;
                        clicked = Stopwatch.GetTimestamp();
                        approve.PerformClick();
                    }
                }
                catch (Exception ex) { error = ex; dialog.Close(); }
            };
            timer.Start();
            bool accepted = await broker.AuthorizeNativeAsync(id, request, owner);
            policy.Inspect = null;
            if (error != null) throw error;
            Check(seen && accepted == (mode == "yes"), "native decision " + mode);
            Check(backgroundReads == (mode == "yes" || mode == "policy" ? 2 : 1),
                  "disk policy verified off the UI thread");
            using (var lease = broker.Consume(id, request))
            {
                Check((lease != null) == accepted, "no implicit approval");
                if (accepted)
                    Check(lease.Deadline >= clicked + Stopwatch.Frequency * 300, "native confirmation time");
            }
        }
    }

    [STAThread]
    static int Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (var host = new Form { Opacity = 0, ShowInTaskbar = false })
        {
            int code = 1;
            host.Shown += async delegate {
                try
                {
                    foreach (var mode in new[] {"cancel","close","enter","escape","policy","revoke","yes"})
                        await TestPrompt(host,mode);
                    await CancelDuringInspection(host, false);
                    using (var temporary = new Form { Opacity = 0, ShowInTaskbar = false })
                    {
                        temporary.Show(host);
                        await CancelDuringInspection(temporary, true);
                    }
                    code = Fixture.Finish();
                }
                catch (Exception ex) { Console.Error.WriteLine(ex.Message); }
                host.BeginInvoke(new Action(host.Close));
            };
            Application.Run(host);
            return code;
        }
    }

    static async Task CancelDuringInspection(Form host, bool close)
    {
        var policy = new PrivacyPolicy();
        var request = Fixture.Request();
        using (var broker = new ApprovalBroker(policy))
        using (var resume = new System.Threading.ManualResetEventSlim())
        {
            var id = broker.Preview(request);
            var started = new TaskCompletionSource<bool>();
            policy.Inspect = () => { started.TrySetResult(true); resume.Wait(3000); };
            var confirm = broker.AuthorizeNativeAsync(id,request,host);
            await started.Task;
            Check(!confirm.IsCompleted, "UI available during verification");
            if (close) host.Close();
            else broker.Cancel();
            resume.Set();
            Check(!await confirm && Application.OpenForms["ApprovalConfirmation"] == null,
                  "cancel before opening");
            Check(broker.Consume(id, request) == null, "no late grant from closing owner");
        }
    }
}
