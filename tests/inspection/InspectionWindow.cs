// Exercise the real desktop and media reader. No fixture hooks in production.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;

internal static class InspectionWindow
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
                    "const pick=file=>[...document.querySelectorAll('#recordings li')].find(row=>row.textContent.includes(file))?.querySelector('.inspectButton');" +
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

    static int reads, cancels;
    static Delegate exchange;
    static readonly System.Threading.ManualResetEventSlim held = new System.Threading.ManualResetEventSlim(false);
    static readonly System.Threading.ManualResetEventSlim resume = new System.Threading.ManualResetEventSlim(false);

    // Deliver one valid initial reply after Stop. The hosted process still performs all reads.
    static R Proxy<S,R>(string op, string id, S status, string body)
    {
        R actual = (R)exchange.DynamicInvoke(op, id, status, body);
        if (op == "cancel") System.Threading.Interlocked.Increment(ref cancels);
        if (op == "inspect" && System.Threading.Interlocked.Increment(ref reads) == 1)
        {
            held.Set();
            if (!resume.Wait(8000)) throw new TimeoutException();
        }
        return actual;
    }

    static void DelayFirstReply(Form studio)
    {
        var controller = window.GetField("imports", Private).GetValue(studio);
        var wire = controller.GetType().GetField("exchange", Private);
        exchange = (Delegate)wire.GetValue(controller);
        var args = wire.FieldType.GetGenericArguments();
        var hook = typeof(InspectionWindow).GetMethod("Proxy", BindingFlags.Static | BindingFlags.NonPublic)
            .MakeGenericMethod(args[2], args[4]);
        wire.SetValue(controller, Delegate.CreateDelegate(wire.FieldType, hook));
    }

    static async Task Open(string file)
    {
        await Expect("open-" + file, "pick('" + file + "') && !pick('" + file + "').disabled && " +
            "(pick('" + file + "').click(),true)");
        await Expect("entered", "e('sourceDialog').open && e('sourceTitle').textContent==='拍摄检查' && " +
            "e('sourceName').textContent==='" + file + "' && e('inspectScope').textContent.includes('拍摄质量尚未检查')" +
            " && !enabled('sourceLocate') && !document.body.textContent.includes('private')");
    }

    static async Task Result(string codec, string duration, string frames, bool rotate)
    {
        await Expect("result-" + codec, "enabled('sourceBack') && e('sourceStatus').textContent==='已读取主视频' && " +
            "e('inspectResult').getClientRects().length && e('inspectCodec').textContent==='" + codec +
            "' && e('inspectDuration').textContent==='" + duration + "' && e('inspectFrames').textContent==='" +
            frames + "' && e('inspectSize').textContent==='" + (rotate ? "180 × 320" : "320 × 180") +
            "' && e('inspectRotation').textContent==='" + (rotate ? "逆时针 90°" : "无旋转（0°）") + "'");
        await Click("sourceBack");
        await Expect("closed", "!e('sourceDialog').open && !e('inspectDuration').textContent && " +
            "document.activeElement.classList.contains('inspectButton')");
    }

    static async Task Filter()
    {
        await Expect("fill", "enabled('findVideos') && (fill('findGoal','步法'),true)");
        await Click("findVideos");
        await Expect("matching", "enabled('findVideos') && e('searchSummary').textContent==='匹配 1 段，共 3 段'" +
            " && e('recordings').textContent.includes('步法练习') && !!pick('vfr-600.mp4')");
    }

    static async Task Both(Form studio)
    {
        DelayFirstReply(studio);
        await Filter();
        await Open("vfr-600.mp4");
        try
        {
            stage = "hold";
            var clock = Stopwatch.StartNew();
            while (!held.IsSet && clock.ElapsedMilliseconds < 5000) await Task.Delay(40);
            if (!held.IsSet) throw new TimeoutException();
            await Click("sourceStop");
            await Expect("stopping", "e('sourceStatus').textContent==='正在取消'");
            await Task.Delay(200);
        }
        finally { resume.Set(); }
        await Expect("stopped", "enabled('inspectRetry') && e('sourceDialog').textContent.includes('已取消')" +
            " && !e('inspectDuration').textContent");
        if (cancels != 1) throw new InvalidDataException();
        await Click("inspectRetry");
        await Result("H.264", "00:00:09.999", "3", false);
        await Expect("retained", "e('findGoal').value==='步法' && enabled('findVideos') && " +
            "e('recordings').textContent.includes('步法练习') && e('count').textContent==='3 段'");
        using (var reader = Create("viewer", "work"))
        {
            view = (WebView2)reader.Controls[0];
            reader.Show();
            await Expect("readonly", "e('mode').dataset.access==='read' && enabled('findVideos')");
            await Open("rot90.mp4");
            await Result("H.264", "00:00:01.200", "12", true);
            await Open("hevc.mp4");
            await Result("HEVC", "00:00:01.200", "12", false);
            reader.Close();
        }
        view = (WebView2)studio.Controls[0];
        if (reads != 2) throw new InvalidDataException();
    }

    static async Task Reopen()
    {
        await Open("hevc.mp4");
        await Result("HEVC", "00:00:01.200", "12", false);
        await Open("rot90.mp4");
        await Expect("missing", "enabled('inspectRetry') && !e('inspectDuration').textContent && " +
            "e('sourceDialog').textContent.includes('找不到原片')");
        await Click("sourceBack");
        await Filter();
        await Open("vfr-600.mp4");
        await Result("H.264", "00:00:09.999", "3", false);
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
                var domain = AppDomain.CreateDomain("Inspection", null, setup);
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
                        if (args[1] == "both") await Both(studio);
                        else if (args[1] == "reopen") await Reopen();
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
