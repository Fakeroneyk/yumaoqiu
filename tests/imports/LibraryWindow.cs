// Exercise the real packaged window in an isolated hidden desktop fixture.
// The test supplies only the chooser's return value. There is no test path in the application.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;

internal static class LibraryWindow
{
    static string stage = "load";
    static int result = 1, picks;
    static Form studio;
    static WebView2 view;
    const BindingFlags Private = BindingFlags.NonPublic | BindingFlags.Instance;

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

    static async Task Select()
    {
        await Click("importPick");
        await Expect("selection", "e('importDialog').open && e('selectedFile').textContent === '合成 片段.mp4'" +
            " && document.querySelector('input[name=storage]:checked').value==='managed'");
    }

    static Delegate exchange;
    static int queryCount;

    static R SlowPage<S, R>(string op, string id, S status, string body)
    {
        var reply = (R)exchange.DynamicInvoke(op, id, status, body);
        if (op == "query")
        {
            ++queryCount;
            if (queryCount == 1) System.Threading.Thread.Sleep(18000);
            if (queryCount == 3) System.Threading.Thread.Sleep(26500);
        }
        return reply;
    }

    static async Task Run(bool reopen)
    {
        await Expect("ready", "enabled('importPick') && e('privacyLabel').textContent==='已开启'");
        if (reopen)
        {
            await Expect("durable", "e('recordings').children.length===1 && e('count').textContent==='1 段'" +
                " && e('recordings').textContent.includes('合成 片段.mp4')");
            return;
        }
        await Expect("empty", "e('count').textContent==='0 段'");
        var controller = studio.GetType().GetField("imports", Private).GetValue(studio);
        var field = controller.GetType().GetField("select", Private);
        if (controller.GetType().Assembly != studio.GetType().Assembly ||
            field.FieldType != typeof(Func<string>)) throw new InvalidDataException();
        string file = Path.GetFullPath("private/合成 片段.mp4");
        if (!File.Exists(file)) throw new IOException();
        field.SetValue(controller, new Func<string>(delegate {
            ++picks;
            if (picks == 1) return null;
            if (picks == 2) return @"\\?\" + file;
            return file;
        }));
        await Click("importPick");
        await Expect("dismissed","enabled('importPick') && e('importTitle').textContent==='已取消'");
        await Click("importPick");
        await Expect("invalid path", "enabled('importPick') && e('importTitle').textContent==='导入未完成' && " +
            "!e('importDialog').open && e('count').textContent==='0 段'");
        await Select();
        await Click("importBack");
        await Expect("unused", "enabled('importPick') && !e('importDialog').open");
        await Select();
        await Click("importStart");
        await Expect("waiting","enabled('importCancel') && !e('transfer').hidden");
        await Click("importCancel");
        await Expect("interrupted","enabled('importPick') && e('importTitle').textContent==='已取消' && e('count').textContent==='0 段'");
        await Select();
        await Click("importStart");
        await Expect("stored","enabled('importPick') && e('importTitle').textContent==='已导入录像'" +
            " && e('recordings').children.length===1 && e('recordings').textContent.includes('托管副本')");
        // Delay only delivery of the post-commit list, then click refresh
        // while the old response is still pending on the same pipe.
        var wire = controller.GetType().GetField("exchange", Private);
        exchange = (Delegate)wire.GetValue(controller);
        var args = wire.FieldType.GetGenericArguments();
        var slow = typeof(LibraryWindow).GetMethod("SlowPage", BindingFlags.Static | BindingFlags.NonPublic)
            .MakeGenericMethod(args[2], args[4]);
        wire.SetValue(controller, Delegate.CreateDelegate(wire.FieldType, slow));
        await Select();
        await Expect("reference","(document.querySelector('input[value=reference]').click(),true)");
        await Click("importStart");
        await Expect("deduplicated","!enabled('refresh') && e('importTitle').textContent.includes('相同内容')");
        await Expect("retry", "enabled('refresh') && e('importTitle').textContent.includes('列表未更新')" +
            " && e('count').hidden && !enabled('importPick')");
        await Click("refresh");
        await Expect("refresh","enabled('importPick') && e('count').textContent==='1 段' && " +
            "!document.body.textContent.includes('private') && e('recordings').textContent.includes('未分析')");
        await Click("refresh");
        await Expect("slow-list", "enabled('refresh') && e('importTitle').textContent.includes('无法读取录像列表')");
        await Click("refresh");
        await Expect("busy-retry", "enabled('refresh') && e('description').textContent.includes('档案正忙')");
        await Click("refresh");
        await Expect("recovered", "enabled('importPick') && e('count').textContent==='1 段' && " +
            "e('recordings').children.length===1 && e('recordings').textContent.includes('托管副本')");
        if (picks != 6 || queryCount != 4 || exchange == null) throw new InvalidOperationException();
    }

    static void Fail(Exception exc)
    {
        Console.Error.WriteLine(stage + " " + exc.GetType().Name);
        result = 1;
    }

    [STAThread]
    public static int Main(string[] args)
    {
        try
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            var type = Assembly.LoadFrom(args[0]).GetType("StudioWindow", true);
            var values = new object[] { Directory.CreateDirectory("browser").FullName,
                                       Directory.CreateDirectory("work").FullName, false };
            using (studio = (Form)Activator.CreateInstance(type, Private, null, values, null))
            {
                studio.ShowInTaskbar = false;
                studio.Opacity = 0;
                view = (WebView2)studio.Controls[0];
                studio.Shown += async delegate {
                    try { await Run(args[1] == "reopen"); result = 0; }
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
