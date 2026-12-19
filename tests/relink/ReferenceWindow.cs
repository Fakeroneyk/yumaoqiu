// The picker and delivery of a single reply are controlled by this test. Use the packaged controller,
// WebView2, private core process and archive protocol throughout.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;

internal static class ReferenceWindow
{
    const BindingFlags Private = BindingFlags.NonPublic | BindingFlags.Instance;
    static string stage = "load";
    static Type window;
    static int result = 1;
    static WebView2 view;

    static async Task Expect(string name, string test)
    {
        stage = name;
        var clock = Stopwatch.StartNew();
        while (clock.ElapsedMilliseconds < 25000)
        {
            if (view.CoreWebView2 != null && view.CoreWebView2.Source == "https://studio.invalid/")
            {
                var script = "(()=>{const e=id=>document.getElementById(id);" +
                    "const enabled=id=>e(id)&&e(id).getClientRects().length&&!e(id).disabled;" +
                    "const first=document.querySelector('#recordings .sourceButton');" +
                    "const fill=(id,v)=>{e(id).value=v;e(id).dispatchEvent(new Event('input',{bubbles:true}))};" +
                    "return Boolean(" + test + ");})()";
                if (await view.ExecuteScriptAsync(script) == "true") return;
            }
            await Task.Delay(50);
        }
        throw new TimeoutException();
    }

    static Task Click(string id)
    {
        return Expect(id, "enabled('"+id+"') && (e('"+id+"').click(),true)");
    }

    static int picks, links, cancels;
    static Delegate exchange;
    static readonly System.Threading.ManualResetEventSlim held = new System.Threading.ManualResetEventSlim(false);
    static readonly System.Threading.ManualResetEventSlim resume = new System.Threading.ManualResetEventSlim(false);

    // Hold the initial response to the second relink while the UI requests a stop.
    // A dropped cancellation would commit the new reference and break the checks below.
    static R Proxy<S,R>(string op, string id, S status, string body)
    {
        R actual = (R)exchange.DynamicInvoke(op, id, status, body);
        if (op == "cancel") System.Threading.Interlocked.Increment(ref cancels);
        if (op == "relink" && System.Threading.Interlocked.Increment(ref links) == 2)
        {
            held.Set();
            if (!resume.Wait(8000)) throw new TimeoutException();
        }
        return actual;
    }

    static void Install(Form studio)
    {
        var controller = window.GetField("imports", Private).GetValue(studio);
        var type = controller.GetType();
        type.GetField("select", Private).SetValue(controller, new Func<string>(delegate {
            ++picks;
            if (picks == 1) return null;
            if (picks > 4) throw new InvalidOperationException();
            return Path.GetFullPath(picks == 2 ? "private/同长错片.mp4" : "private/改名录像.mp4");
        }));
        var wire = type.GetField("exchange", Private);
        exchange = (Delegate)wire.GetValue(controller);
        var args = wire.FieldType.GetGenericArguments();
        var hook = typeof(ReferenceWindow).GetMethod("Proxy", BindingFlags.Static | BindingFlags.NonPublic)
            .MakeGenericMethod(args[2], args[4]);
        wire.SetValue(controller, Delegate.CreateDelegate(wire.FieldType, hook));
    }

    static async Task Source(string file)
    {
        await Expect("entry", "first && !first.disabled && (first.click(),true)");
        await Expect("source", "e('sourceDialog').open && enabled('sourceVerify') && " +
            "e('sourceName').textContent==='" + file + "' && !document.body.textContent.includes('private')");
    }

    static async Task Verify(bool present)
    {
        await Click("sourceVerify");
        await Expect(present ? "verified" : "missing", "enabled('sourceBack') && " +
            (present ? "e('sourceStatus').textContent==='本次核对一致'" :
                       "e('sourceDialog').textContent.includes('找不到原片')"));
    }

    static async Task Filter()
    {
        await Expect("fill", "enabled('findVideos') && (fill('findGoal','接杀'),true)");
        await Click("findVideos");
        await Expect("result", "enabled('findVideos') && e('searchSummary').textContent==='匹配 1 段，共 1 段' && " +
            "e('recordings').textContent.includes('接杀后回中')");
    }

    static async Task Choose(string file)
    {
        await Click("sourceLocate");
        await Expect("candidate", "enabled('sourceConfirm') && e('sourceCandidate').textContent==='" +
            file + "' && e('sourceName').textContent==='原始录像.mp4'");
        await Click("sourceConfirm");
    }

    static async Task Move(Form studio)
    {
        Install(studio);
        await Filter();
        using (var reader = Create("viewer", "work"))
        {
            view = (WebView2)reader.Controls[0];
            reader.Show();
            await Expect("read", "e('mode').dataset.access==='read' && enabled('findVideos')");
            await Source("原始录像.mp4");
            await Expect("protected", "!enabled('sourceLocate') && !enabled('sourceConfirm')");
            await Verify(false);
            await Click("sourceBack");
            view = (WebView2)studio.Controls[0];
            await Source("原始录像.mp4");
            await Verify(false);
            await Click("sourceLocate");
            await Expect("dismiss", "enabled('sourceLocate') && !enabled('sourceConfirm') && " +
                "e('sourceStatus').textContent==='已取消'");
            await Choose("同长错片.mp4");
            await Expect("reject", "enabled('sourceLocate') && !enabled('sourceConfirm') && " +
                "e('sourceStatus').textContent==='文件内容或大小不一致'");
            await Choose("改名录像.mp4");
            try
            {
                stage = "hold";
                var clock = Stopwatch.StartNew();
                while (!held.IsSet && clock.ElapsedMilliseconds < 5000) await Task.Delay(40);
                if (!held.IsSet) throw new TimeoutException();
                await Expect("progress", "!e('sourceChoice').hidden && e('sourceCandidate').textContent==='改名录像.mp4'");
                await Click("sourceStop");
                await Task.Delay(350);
            }
            finally { resume.Set(); }
            await Expect("stop", "enabled('sourceLocate') && !enabled('sourceConfirm') && " +
                "e('sourceStatus').textContent==='已取消'");
            if (cancels != 1) throw new InvalidDataException();
            await Verify(false);
            await Choose("改名录像.mp4");
            await Expect("relinked", "!e('sourceDialog').open && enabled('findVideos') && " +
                "e('searchNote').textContent.includes('已重新关联原片') && e('findGoal').value==='接杀' && " +
                "e('recordings').textContent.includes('改名录像.mp4') && " +
                "e('recordings').textContent.includes('接杀后回中') && e('count').textContent==='1 段'");
            if (picks != 4 || links != 3) throw new InvalidDataException();
            view = (WebView2)reader.Controls[0];
            await Click("findVideos");
            await Expect("old-rev", "enabled('refresh') && e('searchNote').textContent.includes('档案已有更新')");
            await Click("refresh");
            await Expect("new-rev", "enabled('findVideos') && e('recordings').textContent.includes('改名录像.mp4')");
            await Source("改名录像.mp4");
            await Verify(true);
            await Expect("read-only", "!enabled('sourceLocate') && !enabled('sourceConfirm')");
            await Click("sourceBack");
            reader.Close();
        }
        view = (WebView2)studio.Controls[0];
    }

    static async Task Check(bool reopened)
    {
        await Expect("unverified", "first && e('recordings').textContent.includes('未核对')");
        if (reopened) await Filter();
        await Source(reopened ? "改名录像.mp4" : "原始录像.mp4");
        await Verify(true);
        await Click("sourceBack");
        await Expect("once", "e('recordings').textContent.includes('本次一致') && document.activeElement===first");
        await Click("refresh");
        await Expect("reset", "first && !first.disabled && e('recordings').textContent.includes('未核对')" +
            " && !e('recordings').textContent.includes('本次一致')");
    }

    static Form Create(string profile, string work)
    {
        var values = new object[] { Directory.CreateDirectory(profile).FullName,
                                   Directory.CreateDirectory(work).FullName, false };
        var form = (Form)Activator.CreateInstance(window, Private, null, values, null);
        form.ShowInTaskbar = false;
        form.Opacity = 0;
        return form;
    }

    static void Fail(Exception ex)
    {
        Console.Error.WriteLine(stage + " " + ex.GetType().Name);
        result = 1;
    }

    [STAThread]
    public static int Main(string[] args)
    {
        try
        {
            // Run beside the verified runtime without duplicating media binaries.
            if (AppDomain.CurrentDomain.IsDefaultAppDomain())
            {
                var setup = new AppDomainSetup { ApplicationBase = Path.GetDirectoryName(args[0]) };
                var domain = AppDomain.CreateDomain("Reference", null, setup);
                return domain.ExecuteAssembly(Assembly.GetExecutingAssembly().Location, args);
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            window = Assembly.LoadFrom(args[0]).GetType("StudioWindow", true);
            using (var studio = Create("profile-" + args[1], "work"))
            {
                view = (WebView2)studio.Controls[0];
                studio.Shown += async delegate {
                    try
                    {
                        await Expect("ready", "enabled('importPick') && e('privacyLabel').textContent==='已开启'");
                        if (args[1] == "original") await Check(false);
                        else if (args[1] == "move") await Move(studio);
                        else if (args[1] == "reopen") await Check(true);
                        else throw new ArgumentException();
                        result = 0;
                    }
                    catch (Exception ex) { Fail(ex); }
                    finally { studio.Close(); }
                };
                Application.ThreadException += (s,e) => { Fail(e.Exception); Application.Exit(); };
                Application.Run(studio);
            }
            if (result == 0) Console.WriteLine("PASS " + args[1]);
            else Console.Error.WriteLine("stopped " + stage);
            return result;
        }
        catch (Exception ex) { Fail(ex); return 1; }
    }
}
