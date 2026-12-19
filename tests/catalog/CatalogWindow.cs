// Supply the picker result and, in Delays only, hold two genuine replies.
// Use the packaged controller,
// WebView2, private core process and archive protocol throughout.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;

internal static class CatalogWindow
{
    const BindingFlags Private = BindingFlags.NonPublic | BindingFlags.Instance;
    const string Empty = "['Session','Opponent','Goal'].every(k=>!e('edit'+k).value)";
    const string Filled = "e('editSession').value==='周六 Ａ２' && e('editOpponent').value==='小陈 / 小林'" +
        " && e('editGoal').value==='接杀后回中🏸'";
    const string One = "enabled('findVideos') && e('recordings').children.length===1" +
        " && e('searchSummary').textContent==='匹配 1 段，共 1 段' && " +
        "Array.from(e('recordings').querySelectorAll('.record-value'),v=>v.textContent)" +
        ".join('|')==='周六 Ａ２|小陈 / 小林|接杀后回中🏸'";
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
                    "const first=document.querySelector('#recordings .infoButton');" +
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

    static async Task Open(string name, string test)
    {
        await Expect("open-" + name, "first && !first.disabled && (first.click(),true)");
        await Expect(name, "e('infoDialog') && e('infoDialog').open && " + test);
    }

    static async Task Save(string name, int count, string condition)
    {
        await Click("infoCheck");
        await Expect("compare-" + name, "!e('infoCompare').hidden && " +
            "document.querySelectorAll('#infoCompare .change').length===" + count);
        await Click("infoSave");
        await Expect(name, "!e('infoDialog').open && enabled('findVideos') && " +
            "e('searchNote').textContent==='录像资料已保存。' && " + condition);
    }

    static async Task Import(Form studio)
    {
        await Expect("empty", "e('count').textContent==='0 段' && !e('findVideos')");
        var controller = window.GetField("imports", Private).GetValue(studio);
        var field = controller.GetType().GetField("select", Private);
        string file = Path.GetFullPath("private/合成 片段.mp4");
        if (!File.Exists(file)) throw new IOException();
        field.SetValue(controller, new Func<string>(()=>file));
        await Click("importPick");
        await Expect("picker", "e('importDialog').open && e('selectedFile').textContent==='合成 片段.mp4'" +
            " && document.querySelector('input[name=storage]:checked').value==='managed'");
        await Click("importStart");
        await Expect("import", "enabled('importPick') && e('count').textContent==='1 段' && " +
            "e('recordings').textContent.includes('托管副本')");
        await Open("blank", Empty + " && !enabled('infoRestore') && e('infoName').textContent==='合成 片段.mp4'");
        await Expect("draft", "(fill('editGoal','取消示例'),true)");
        await Click("infoBack");
        await Expect("cancel", "!e('infoDialog').open && document.activeElement===first");
        await Open("after-cancel", Empty);
        await Expect("fill", "(fill('editSession','周六 Ａ２'),fill('editOpponent','小陈 / 小林')," +
            "fill('editGoal','接杀后回中🏸'),true)");
        await Save("save", 3, One + " && document.activeElement===first");
    }

    static async Task Reopen(Form studio)
    {
        await Expect("loaded", "enabled('findVideos') && e('count').textContent==='1 段'");
        await Expect("conditions", "(fill('findSession','a2'),fill('findOpponent','小陈'),fill('findGoal','接杀'),true)");
        await Click("findVideos");
        await Expect("three", One + " && document.activeElement===e('searchSummary')");
        await Expect("miss", "(fill('findGoal','小陈'),true)");
        await Click("findVideos");
        await Expect("no-match", "enabled('clearFilters') && !e('noMatches').hidden && !first" +
            " && e('searchSummary').textContent==='匹配 0 段，共 1 段'");
        await Click("clearFilters");
        await Expect("reset", One + " && ['Session','Opponent','Goal'].every(k=>!e('find'+k).value)");
        using (var reader = Create("reader", "work"))
        {
            view = (WebView2)reader.Controls[0];
            reader.Show();
            await Expect("shared", "e('mode').dataset.access==='read' && !enabled('importPick') && enabled('findVideos')");
            await ReadOnly();
            view = (WebView2)studio.Controls[0];
            await Open("previous", Filled + " && e('infoRevision').textContent==='修订 2'");
            await Click("infoClear");
            await Expect("cleared", Empty);
            await Save("clear", 3, "!e('recordings').querySelector('.record-value')");
            await Open("cleared-saved", Empty + " && e('infoRevision').textContent==='修订 3'");
            await Click("infoRestore");
            await Expect("restored", Filled);
            await Save("restore", 3, One);
            view = (WebView2)reader.Controls[0];
            await Click("findVideos");
            await Expect("stale", "enabled('refresh') && e('searchNote').textContent.includes('档案已有更新')");
            await Click("refresh");
            await Expect("new-snapshot", "enabled('findVideos') && e('searchSummary').dataset.active==='false'");
            await ReadOnly();
            reader.Close();
        }
        view = (WebView2)studio.Controls[0];
        await Open("latest", Filled + " && e('infoRevision').textContent==='修订 4'");
        await Click("infoBack");
        await Click("privacyMenu");
        await Expect("privacy", "e('privacyDialog').open && e('privacyLabel').textContent==='已开启' && " +
            "!document.body.textContent.includes('private')");
        await Click("privacyClose");
    }

    static async Task ReadOnly()
    {
        await Open("readonly", Filled + " && e('infoCheck').hidden && e('infoOptions').hidden && " +
            "['Session','Opponent','Goal'].every(k=>e('edit'+k).readOnly)");
        await Click("infoBack");
    }

    static async Task Many()
    {
        await Expect("seeded", "enabled('findVideos') && e('count').textContent==='43 段'");
        await Expect("filter", "(fill('findGoal','步法'),true)");
        await Click("findVideos");
        await Expect("first", "enabled('libraryNext') && e('range').textContent==='1–20 段' && " +
            "e('searchSummary').textContent==='匹配 21 段，共 43 段' && e('recordings').children.length===20");
        await Click("libraryNext");
        await Expect("last", "enabled('libraryPrev') && !enabled('libraryNext') && e('range').textContent==='21–21 段'" +
            " && e('recordings').children.length===1");
        await Open("oldest", "e('infoName').textContent==='合成-00.mp4' && e('editGoal').value==='步法'");
        await Click("infoClear");
        await Save("first-again", 1, "e('searchSummary').textContent==='匹配 20 段，共 43 段'" +
            " && e('range').textContent==='1–20 段' && e('pagination').hidden && e('recordings').children.length===20" +
            " && e('findGoal').value==='步法' && document.activeElement===e('searchSummary')");
        await Click("clearFilters");
        await Expect("all", "enabled('libraryNext') && e('searchSummary').textContent==='匹配 43 段，共 43 段'");
    }

    static Delegate exchange;
    static int holds, picks;
    static readonly System.Threading.ManualResetEventSlim allowReply =
        new System.Threading.ManualResetEventSlim(false);

    static R Hold<S,R>(string op, string id, S status, string body)
    {
        R reply = (R)exchange.DynamicInvoke(op, id, status, body);
        if ((op == "find" && holds == 0) || (op == "annotate" && holds == 1))
        {
            System.Threading.Interlocked.Increment(ref holds);
            if (!allowReply.Wait(45000)) throw new TimeoutException();
        }
        return reply;
    }

    static async Task Delays(Form studio)
    {
        await Expect("loaded-delay", "enabled('libraryNext') && e('count').textContent==='43 段'");
        var controller = window.GetField("imports", Private).GetValue(studio);
        var type = controller.GetType();
        type.GetField("select", Private).SetValue(controller, new Func<string>(delegate {
            ++picks;
            return null;
        }));
        var wire = type.GetField("exchange", Private);
        exchange = (Delegate)wire.GetValue(controller);
        var types = wire.FieldType.GetGenericArguments();
        var hook = typeof(CatalogWindow).GetMethod("Hold", BindingFlags.Static | BindingFlags.NonPublic)
            .MakeGenericMethod(types[2], types[4]);
        wire.SetValue(controller, Delegate.CreateDelegate(wire.FieldType, hook));
        try
        {
            await Click("findVideos");
            await Expect("find-timeout", "enabled('importPick') && e('searchNote').textContent.includes('超时')");
            if (holds != 1) throw new InvalidOperationException();
            await BusyPick();
            await Click("libraryNext");
            await Expect("page-busy", "enabled('libraryNext') && e('range').textContent==='1–20 段' && " +
                "e('importTitle').textContent==='无法读取录像列表' && e('importDetail').textContent.includes('忙')");
            allowReply.Set();
            await Click("refresh");
            await Expect("drained", "enabled('findVideos') && !e('searchNote').textContent");
            await Click("importPick");
            await Expect("normal-pick", "enabled('importPick') && e('importTitle').textContent==='已取消'");
            if (picks != 1) throw new InvalidOperationException();
            allowReply.Reset();
            await Open("before-timeout", Empty + " && e('infoName').textContent==='合成-42.mp4'");
            await Expect("edit", "(fill('editSession','慢写练习'),true)");
            await Click("infoCheck");
            await Click("infoSave");
            await Expect("write-timeout", "enabled('infoBack') && e('infoNote').textContent.includes('超时')" +
                " && e('editSession').readOnly && e('editSession').value==='慢写练习'");
            if (holds != 2) throw new InvalidOperationException();
            await Click("infoBack");
            await Expect("retained", "!e('draftHint').hidden && first.dataset.draft==='true'");
            await BusyPick();
            if (picks != 1) throw new InvalidOperationException();
            allowReply.Set();
            await Click("refresh");
            await Expect("refresh-slow", "enabled('findVideos') && first.dataset.draft==='true'");
            await Open("already-committed", "e('infoRevision').textContent==='修订 66' && " +
                "e('infoNote').textContent.includes('无需保存') && e('editSession').value==='慢写练习'");
            await Click("infoBack");
            await Expect("recovered", "enabled('findVideos') && e('draftHint').hidden && " +
                "e('recordings').textContent.includes('慢写练习')");
        }
        finally { allowReply.Set(); }
    }

    static async Task BusyPick()
    {
        await Click("importPick");
        await Expect("pick-busy", "enabled('refresh') && enabled('importPick') && " +
            "e('importTitle').textContent==='导入未完成' && e('importDetail').textContent.includes('忙')");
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
                var domain = AppDomain.CreateDomain("Catalog", null, setup);
                return domain.ExecuteAssembly(Assembly.GetExecutingAssembly().Location, args);
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            window = Assembly.LoadFrom(args[0]).GetType("StudioWindow", true);
            using (var studio = Create("profile-" + args[1], (args[1] == "many" || args[1] == "delays") ? "seed" : "work"))
            {
                view = (WebView2)studio.Controls[0];
                studio.Shown += async delegate {
                    try
                    {
                        await Expect("ready", "enabled('importPick') && e('privacyLabel').textContent==='已开启'");
                        if (args[1] == "import") await Import(studio);
                        else if (args[1] == "reopen") await Reopen(studio);
                        else if (args[1] == "many") await Many();
                        else if (args[1] == "delays") await Delays(studio);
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
