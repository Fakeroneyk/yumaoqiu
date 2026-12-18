// Real policy, request, native prompt and send capability. Never starts a transfer.
using System;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static class NativePolicy
{
    static int checks;
    static void Check(bool condition, string name)
    {
        if (!condition) throw new Exception("NativePolicy " + name);
        checks++;
    }

    static async Task Run(Form host)
    {
        string archive = Guid.NewGuid().ToString("N");
        var request = CoachRequest.Probe(archive, new string('a',64), 1, 2,
            "https://coach.invalid/v1/chat/completions", "local-evaluation-1", false, false);
        using (var owner = PrivacyPolicy.Open(Environment.CurrentDirectory, archive, false))
        using (var reader = PrivacyPolicy.Open(Environment.CurrentDirectory, archive, true))
        using (var broker = new ApprovalBroker(owner))
        using (var other = new ApprovalBroker(reader))
        {
            Check(broker.Preview(request) == null, "starts protected");
            await owner.RelaxAsync(() => true);
            Check(other.Preview(request) == null, "reader cannot preview");

            // Even a second relaxation before the user clicks cannot revive an old dialog.
            foreach (bool replace in new[] { true, false })
            {
                var id = await Task.Run(() => broker.Preview(request));
                Check(id != null, "preview");
                var grant = broker.AuthorizeNativeAsync(id, request, host);
                Form prompt = null;
                for (int i = 0; i < 200 && !grant.IsCompleted; ++i)
                {
                    prompt = Application.OpenForms["ApprovalConfirmation"];
                    if (prompt != null && prompt.Visible) break;
                    await Task.Delay(15);
                }
                Check(prompt != null && prompt.Visible && prompt.Opacity == 0, "hidden modal");
                if (replace)
                {
                    await reader.TightenAsync();
                    Check(owner.RelaxedGeneration(archive) < 0, "reader tightened");
                    await owner.RelaxAsync(() => true);
                    Check(owner.RelaxedGeneration(archive) > 0, "new generation");
                }
                if (!prompt.IsDisposed) ((Button)prompt.Controls.Find("AllowOnce",true)[0]).PerformClick();
                Check(await grant == !replace, "generation verified");
                using (var lease = await Task.Run(() => broker.Consume(id, request)))
                {
                    Check((lease != null) == !replace, "lease only after current native confirmation");
                    if (lease == null) continue;
                    Check(lease.Valid && !lease.Complete && !lease.MayHaveSent, "no transfer");
                    broker.Cancel();
                    Check(!lease.Valid && !lease.MayHaveSent && !broker.Accept(lease, request),
                          "cancelled before any write");
                }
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
                try { await Run(host); Console.WriteLine("OK " + checks); code = 0; }
                catch (Exception ex) { Console.Error.WriteLine(ex.GetType().Name + " " + ex.Message); }
                finally
                {
                    var prompt = Application.OpenForms["ApprovalConfirmation"];
                    if (prompt != null) prompt.Close();
                    host.BeginInvoke(new Action(host.Close));
                }
            };
            Application.Run(host);
            return code;
        }
    }
}
