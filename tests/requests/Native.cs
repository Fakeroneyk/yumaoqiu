using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;

// This test loads the actual approved host binary. It has no UI message
// bridge, no credential input and no channel apart from the synthetic sink.
internal static class Native
{
    const BindingFlags Instance = BindingFlags.NonPublic | BindingFlags.Instance;
    const BindingFlags Static = BindingFlags.NonPublic | BindingFlags.Static;
    const string Model = "local-evaluation-1";
    const string Endpoint = "https://coach.invalid/v1/chat/completions";
    static readonly string Archive = new string('c',32), Snapshot = new string('d',64);
    static readonly string Work = Path.Combine(Environment.CurrentDirectory,"工作区");
    static readonly UTF8Encoding Utf8 = new UTF8Encoding(false,true);
    static Assembly product;
    static int checks, result = 1;
    static string stage;

    static void Need(bool ok)
    {
        if (!ok) throw new InvalidOperationException();
        ++checks;
    }

    static object Call(object target, string method, params object[] args)
    {
        Need(target.GetType().Assembly == product);
        return target.GetType().GetMethod(method,Instance).Invoke(target,args);
    }

    static bool State(object target, string name)
    {
        Need(target.GetType().Assembly == product);
        return (bool)target.GetType().GetProperty(name,Instance).GetValue(target);
    }

    static IDisposable Open(bool viewer)
    {
        return (IDisposable)product.GetType("PrivacyPolicy",true).GetMethod("Open",Static)
            .Invoke(null,new object[]{ Work,Archive,viewer });
    }

    static async Task Change(object actor, bool protect)
    {
        Task<string> change = protect ? (Task<string>)Call(actor,"TightenAsync")
            : (Task<string>)Call(actor,"RelaxAsync",new Func<bool>(() => true));
        string answer = await change;
        Need(answer.Contains("\"saved\":true") && answer.Contains("\"enabled\":" + (protect ? "true" : "false")));
    }

    static async Task Until(Func<bool> test)
    {
        var timer = Stopwatch.StartNew();
        while (!test())
        {
            if (timer.ElapsedMilliseconds > 6000) throw new TimeoutException();
            await Task.Delay(10);
        }
    }

    static TextBox Field(Form prompt, string name)
    {
        var box = (TextBox)prompt.Controls.Find(name,true).Single();
        Need(box.ReadOnly && box.Visible && box.Text.Length > 0);
        return box;
    }

    static async Task CheckRound(Form window, object broker, object request, object reader, string mode)
    {
        stage = mode + "-preview";
        string id = (string)Call(broker,"Preview",request);
        Need(!String.IsNullOrEmpty(id));
        var accepted = (Task<bool>)Call(broker,"AuthorizeNativeAsync",id,request,window);
        const string name = "ApprovalConfirmation";
        await Until(() => Application.OpenForms[name] != null && Application.OpenForms[name].Visible);
        byte[] shown;
        Form dialog = Application.OpenForms[name];
        try
        {
            Need(dialog.GetType().Assembly == product && dialog.Opacity == 0 && dialog.Owner == window);
            var cancel = (Button)dialog.Controls.Find("CancelSend",true).Single();
            var confirm = (Button)dialog.Controls.Find("AllowOnce",true).Single();
            stage = mode + "-default";
            Need(dialog.AcceptButton == cancel);
            Need(dialog.CancelButton == cancel);
            await Until(() => dialog.ActiveControl == cancel);
            stage = mode + "-fields";
            Need(dialog.Controls.Find("Purpose",true).Single().Text.Contains("连接测试"));
            Need(dialog.Controls.Find("Risk",true).Single().Text.Contains("收费"));
            Need(Field(dialog,"Endpoint").Text == Endpoint && Field(dialog,"Model").Text == Model);
            var summary = Field(dialog,"Summary").Text;
            ((TabControl)dialog.Controls.Find("PreviewTabs",true).Single()).SelectedIndex = 1;
            var json = Field(dialog,"Body").Text;
            Need(summary.Contains("虚构") && json.Contains(summary) && json.Contains(Model));
            shown = Utf8.GetBytes(json);
            Need(shown.SequenceEqual((byte[])Call(request,"CopyBody")));
            stage = mode + "-decision";
            if (mode == "revoke") await Change(reader,true);
            if (mode == "cancel") cancel.PerformClick();
            else if (!accepted.IsCompleted && !dialog.IsDisposed && dialog.Visible) confirm.PerformClick();
        }
        finally
        {
            if (dialog.Visible && !dialog.IsDisposed) dialog.Close();
        }
        bool shouldSend = mode == "allow" || mode == "partial";
        Need(await accepted == shouldSend);
        using (var lease = (IDisposable)Call(broker,"Consume",id,request))
        {
            Need((lease != null) == shouldSend && Call(broker,"Consume",id,request) == null);
            if (!shouldSend)
            {
                Console.WriteLine(mode + " denied");
                return;
            }
            Need(State(lease,"Valid") && !State(lease,"MayHaveSent"));
            string binding = (string)request.GetType().GetField("Binding",Instance).GetValue(request);
            stage = mode + "-dispatch";
            using (var sink = new MemorySink())
            {
                bool partial = mode == "partial";
                if (partial) sink.Hold(SendStage.Writable,17);
                Need(sink.StartWith((exe,dir,hash) => (bool)Call(lease,"Start",exe,dir,hash),binding));
                if (partial)
                {
                    await Until(() => sink.Arrived);
                    Need(sink.Count == 17);
                    await Change(reader,true);
                    sink.Release();
                }
                await Until(() => sink.Done && State(lease,"Finished"));
                Need(sink.Connections == 1 && sink.Bytes.SequenceEqual(shown.Take(partial ? 17 : shown.Length)));
                Need(State(lease,"MayHaveSent") && State(lease,"Complete") == !partial);
                Need((bool)Call(broker,"Accept",lease,request) == !partial);
                Need(!(bool)Call(broker,"Accept",lease,request));
                Console.WriteLine(mode + " received=" + sink.Count);
            }
        }
    }

    static async Task Run(Form form)
    {
        stage = "load";
        Directory.CreateDirectory(Work);
        var request = product.GetType("CoachRequest",true).GetMethod("Probe",Static).Invoke(null,
            new object[]{ Archive,Snapshot,2L,3L,Endpoint,Model,false,false });
        using (var owner = Open(false))
        using (var reader = Open(true))
        using (var broker = (IDisposable)Activator.CreateInstance(product.GetType("ApprovalBroker",true),
                   Instance,null,new object[]{owner},null))
        {
            Need(Call(broker,"Preview",request) == null);
            await Change(owner,false);
            await CheckRound(form,broker,request,reader,"cancel");
            await CheckRound(form,broker,request,reader,"revoke");
            Need(Call(broker,"Preview",request) == null);
            await Change(owner,false);
            await CheckRound(form,broker,request,reader,"allow");
            await CheckRound(form,broker,request,reader,"partial");
            Need(Call(broker,"Preview",request) == null);
        }
        Console.WriteLine("PASS " + checks);
    }

    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length != 1) return 2;
        product = Assembly.LoadFile(args[0]);
        Application.EnableVisualStyles();
        using (var form = new Form { Opacity = 0, ShowInTaskbar = false })
        {
            form.Shown += async delegate {
                try { await Run(form); result = 0; }
                catch (Exception e) { Console.Error.WriteLine(stage + " " + checks + " " + e.GetBaseException().GetType().Name); }
                finally { form.Close(); }
            };
            Application.Run(form);
        }
        return result;
    }
}
