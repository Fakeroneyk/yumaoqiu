// Hidden in-process WinForms checks, interacting only with the test application's controls.
using System;
using System.Collections.Generic;
using System.IO;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static class PrivacyWindow
{
    static int checks;
    static readonly List<string> posts = new List<string>();
    static string Last { get { return posts[posts.Count-1]; } }
    static void Check(bool test)
    {
        if (!test) throw new Exception("Privacy check " + (checks+1) + " failed.");
        checks++;
    }

    static PrivacySession New(Form owner, PrivacyPolicy policy, bool reader, bool diagnose,
                              Func<bool> active)
    {
        var session = new PrivacySession(owner,policy,reader,diagnose,active,posts.Add);
        session.Poll(true);
        return session;
    }

    static async Task Wait(Func<bool> test)
    {
        for (int tries = 0; tries < 200; tries++)
        {
            if (test()) return;
            await Task.Delay(15);
        }
        throw new TimeoutException("No UI change after privacy check " + checks);
    }

    static Form Dialog { get { return Application.OpenForms["PrivacyConfirmation"]; } }

    static async Task<Form> Open(PrivacySession session)
    {
        session.Handle("privacy.set:off");
        session.Handle("privacy.set:off");
        await Wait(() => Dialog != null && Dialog.Visible);
        var prompt = Dialog;
        Check(prompt.Opacity == 0 && !prompt.ShowInTaskbar);
        Check(prompt.AcceptButton == prompt.CancelButton &&
            ((Control)prompt.CancelButton).Name == "CancelPrivacy");
        Check(prompt.ActiveControl == (Control)prompt.CancelButton &&
            prompt.CancelButton.DialogResult == DialogResult.Cancel);
        Check(Last.Contains("\"pending\":true") && Last.Contains("\"canRelax\":false"));
        return prompt;
    }

    static async Task Test(Form owner)
    {
        bool active = true;
        foreach (var variant in new[] {"reader","diagnose","inactive"})
        {
            var blocked = PrivacyPolicy.Open(".","test",variant == "reader");
            using (var gate = New(owner,blocked,variant == "reader",variant == "diagnose",() => variant != "inactive"))
            {
                gate.Handle("privacy.set:off");
                await Task.Delay(100);
                Check(PrivacyPolicy.Attempts == 0 && Dialog == null && blocked.Enabled);
                if (variant == "reader")
                {
                    int before = PrivacyPolicy.Tightens;
                    gate.Handle("privacy.set:on");
                    await Wait(() => PrivacyPolicy.Tightens > before && Last.Contains("\"pending\":false"));
                }
            }
            Check(blocked.Closed);
        }
        var policy = PrivacyPolicy.Open(".","test",false);
        using (var session = New(owner,policy,false,false,() => active))
        {
            int initial = posts.Count;
            session.Poll(false);
            Check(initial == posts.Count);
            session.Handle("privacy.inspect");
            Check(initial+1 == posts.Count);
            var dialog = await Open(session);
            var key = typeof(Form).GetMethod("ProcessDialogKey",
                 System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic);
            Check((bool)key.Invoke(dialog, new object[] { Keys.Escape }));
            await Wait(() => Dialog == null && Last.Contains("cancelled"));
            Check(policy.Enabled && policy.Approved == 0);
            dialog = await Open(session);
            dialog.CancelButton.PerformClick();
            await Wait(() => Dialog == null && Last.Contains("cancelled"));
            Check(policy.Enabled && PrivacyPolicy.Attempts == 2 && policy.Approved == 0);

            dialog = await Open(session);
            ClickYes(dialog);
            await Wait(() => Dialog == null && Last.Contains("\"enabled\":false"));
            Check(policy.Approved == 1);
            session.OnRefresh();
            session.Poll(true);
            Check(Last.Contains("\"enabled\":false") && Last.Contains("\"saved\":true"));
            session.Handle("privacy.set:on");
            Check(policy.Enabled);
            await Wait(() => Last.Contains("\"pending\":false"));

            await Open(session);
            session.OnRefresh();
            await Wait(() => Dialog == null && Last.Contains("\"pending\":false"));
            Check(policy.Approved == 1 && policy.Enabled);

            int before = PrivacyPolicy.Attempts;
            session.Handle("privacy.set:off");
            ++policy.Generation;
            await Task.Delay(100);
            Check(Dialog == null && PrivacyPolicy.Attempts == before);

            await Open(session);
            session.Handle("privacy.set:on");
            await Wait(() => Dialog == null && Last.Contains("\"pending\":false"));
            Check(policy.Approved == 1 && policy.Enabled);
            await Open(session);
            await policy.TightenAsync();
            session.Poll(false);
            await Wait(() => Dialog == null);
            Check(policy.Approved == 1 && policy.Enabled);
            session.Handle("privacy.set:off");
            session.Handle("privacy.set:on");
            await Task.Delay(150);
            Check(policy.Enabled && Dialog == null);

            policy.Defer = true;
            dialog = await Open(session);
            ClickYes(dialog);
            await Wait(() => Dialog == null);
            session.Handle("privacy.set:on");
            await Wait(() => Last.Contains("\"pending\":false"));
            policy.Gate.SetResult(true);
            await Task.Delay(100);
            Check(policy.Enabled && policy.Approved == 1 && Last.Contains("\"enabled\":true"));

            policy.Fail = true;
            session.Handle("privacy.set:on");
            await Wait(() => Last.Contains("\"saved\":false"));
            Check(Last.Contains("\"enabled\":true") && Last.Contains("failed"));
            int tries = PrivacyPolicy.Attempts;
            session.Handle("privacy.set:off");
            await Task.Delay(100);
            Check(tries == PrivacyPolicy.Attempts && Dialog == null);
            policy.Fail = false;
            session.Handle("privacy.set:on");
            await Wait(() => Last.Contains("\"saved\":true") && Last.Contains("\"pending\":false"));
            policy.BreakRead = true;
            session.Poll(false);
            Check(!Last.Contains("private") && Last.Contains("\"saved\":false"));
            policy.BreakRead = false;
            session.Poll(false);

            await Open(session);
            active = false;
            session.Poll(false);
            await Wait(() => Dialog == null);
            Check(policy.Enabled && policy.Approved == 1);
            active = true;
            session.Poll(true);
            dialog = await Open(session);
            ClickYes(dialog);
            await Wait(() => Last.Contains("\"enabled\":false"));
            // A failed archive query, unlike an in-progress refresh,
            // must synchronously tighten while the archive is unavailable.
            active = false;
            session.Handle("privacy.set:on");
            Check(policy.Enabled);
            await Task.Delay(100);
            Check(Last.Contains("\"enabled\":true") && Last.Contains("\"saved\":false"));
            active = true;
            session.Poll(true);
            Check(Last.Contains("\"enabled\":true") && Last.Contains("\"saved\":true"));
            await Open(session);
            session.Dispose();
            await Wait(() => Dialog == null);
        }
        Check(policy.Closed && policy.Approved == 2 && policy.Enabled);
    }

    static void ClickYes(Form prompt)
    {
        ((Button)prompt.Controls.Find("RelaxPrivacy",true)[0]).PerformClick();
    }

    [STAThread]
    static int Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (var host = new Form {Opacity = 0, ShowInTaskbar = false})
        {
            int code = 1;
            host.Shown += async delegate {
                try { await Test(host); code = 0; }
                catch (Exception e) { Console.Error.WriteLine(e); }
                finally
                {
                    if (Dialog != null) Dialog.Close();
                    host.BeginInvoke(new Action(host.Close));
                }
            };
            Application.Run(host);
            Console.WriteLine("Privacy checks " + checks);
            return code;
        }
    }
}
