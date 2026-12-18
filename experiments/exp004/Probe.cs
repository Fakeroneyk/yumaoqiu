using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class Probe : Form
{
    const string Origin = "https://studio.invalid/";
    readonly WebView2 view = new WebView2();
    readonly Timer timer = new Timer { Interval = 26000 };
    readonly Stopwatch watch = Stopwatch.StartNew();
    readonly string report;
    readonly string clip;
    CoreWebView2Environment environment;
    bool ended;
    int rejected, blocked, external, media, partial;
    long initMs, pageMs;
    string seek = "0", version = "unknown", stage = "init";

    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length != 1 || !Regex.IsMatch(args[0],@"\A(cold|warm|hevc|preview)\z")) return 2;
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (var form = new Probe(args[0] + ".txt"))
        {
            Application.ThreadException += delegate(object sender, System.Threading.ThreadExceptionEventArgs e) {
                form.Finish("thread_" + e.Exception.GetType().Name);
            };
            Application.Run(form);
        }
        return 0;
    }

    Probe(string output)
    {
        report = output;
        clip = output == "hevc.txt" ? "hevc.mp4" : output == "preview.txt" ? "preview.mp4" : "sample.mp4";
        ShowInTaskbar = false;
        Opacity = 0;
        Width = 800; Height = 520;
        view.Dock = DockStyle.Fill;
        Controls.Add(view);
        Shown += Begin;
        timer.Tick += delegate { Finish("timeout"); };
    }

    async void Begin(object sender, EventArgs args)
    {
        timer.Start();
        try
        {
            var options = new CoreWebView2EnvironmentOptions();
            options.AdditionalBrowserArguments =
                "--disable-background-networking --disable-component-update --disable-sync --no-first-run " +
                "--no-proxy-server --host-resolver-rules=\"MAP * ~NOTFOUND\"";
            var profile = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "local-profile");
            environment = await CoreWebView2Environment.CreateAsync(null, profile, options);
            stage = "attach";
            version = environment.BrowserVersionString;
            await view.EnsureCoreWebView2Async(environment);
            var core = view.CoreWebView2;
            core.Settings.AreHostObjectsAllowed = false;
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.AreDefaultContextMenusEnabled = false;
            core.Settings.AreDefaultScriptDialogsEnabled = false;
            core.Settings.IsWebMessageEnabled = true;
            core.Settings.IsGeneralAutofillEnabled = false;
            core.Settings.IsPasswordAutosaveEnabled = false;
            core.NavigationStarting += (s, e) => { e.Cancel = e.Uri != Origin; };
            core.NewWindowRequested += (s, e) => { e.Handled = true; };
            core.PermissionRequested += (s, e) => { e.State = CoreWebView2PermissionState.Deny; };
            core.DownloadStarting += (s,e) => {e.Cancel = true;};
            core.WebMessageReceived += Receive;
            core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All,
                CoreWebView2WebResourceRequestSourceKinds.All);
            core.WebResourceRequested += Serve;
            core.ProcessFailed += (s,e) => Finish("process_" + e.ProcessFailedKind);
            initMs = watch.ElapsedMilliseconds;
            stage = "navigate";
            core.Navigate(Origin);
        }
        catch (Exception e) { Finish(e.GetType().Name + "_" + e.HResult.ToString("X")); }
    }

    void Respond(CoreWebView2WebResourceRequestedEventArgs e, Stream stream, int code, string reason, string headers)
    {
        e.Response = environment.CreateWebResourceResponse(stream, code, reason, headers +
            "\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff");
    }

    void Serve(object sender, CoreWebView2WebResourceRequestedEventArgs e)
    {
        var r = e.Request;
        if (r.Method == "GET" && r.Uri == Origin)
        {
            var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("probe.html");
            Respond(e,stream,200,"OK","Content-Type: text/html; charset=utf-8\r\n" +
                "Content-Security-Policy: default-src 'none'; script-src 'nonce-probe'; " +
                "connect-src 'self'; media-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'");
            return;
        }
        if (r.Method == "GET" && r.Uri == Origin + "media/item")
        {
            media++;
            long first,last,size=new FileInfo(clip).Length;
            bool range = r.Headers.Contains("Range");
            if (!Clip.Range(range ? r.Headers.GetHeader("Range") : null, size, out first, out last))
            {
                Respond(e,null,416,"Range Not Satisfiable","Content-Range: bytes */" + size);
                return;
            }
            if (range) partial++;
            long n=last-first+1;
            var data=new Clip(clip,first,n);
            Respond(e,data,range ? 206 : 200,range ? "Partial Content" : "OK",
                "Content-Type: video/mp4\r\nAccept-Ranges: bytes\r\nContent-Length: " + n +
                (range ? "\r\nContent-Range: bytes " + first + "-" + last + "/" + size : ""));
            return;
        }
        blocked++;
        if (!r.Uri.StartsWith(Origin,StringComparison.Ordinal)) external++;
        Respond(e,null,403,"Forbidden","Content-Type: text/plain");
    }

    void Receive(object sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        if (e.Source != Origin || view.CoreWebView2.Source != Origin) { Finish("wrong_origin"); return; }
        string body = e.TryGetWebMessageAsString();
        if (body == "start" && stage == "navigate" && rejected==1)
        {
            pageMs=watch.ElapsedMilliseconds;
            stage = "seek";
            view.CoreWebView2.PostWebMessageAsString("ack");
        }
        else if (stage == "seek" && Regex.IsMatch(body,@"^ok:\d\.\d{6}$"))
        {
            seek = body.Substring(3);
            Finish("pass");
        }
        else if (Regex.IsMatch(body,@"^error:[a-z_\d]+$")) Finish(body);
        else if (++rejected == 1) view.CoreWebView2.PostWebMessageAsString("invalid");
        else Finish("unexpected_message");
    }

    void Finish(string result)
    {
        if (ended) return;
        ended=true;
        timer.Stop();
        File.WriteAllLines(report,new string[]{
            "status="+result,"stage="+stage,"runtime="+version, "init_ms="+initMs,"page_ms="+pageMs,
            "done_ms="+watch.ElapsedMilliseconds,"rejected="+rejected, "blocked="+blocked,
            "media="+media,"range="+partial,"external="+external,"seek="+seek,
            "host_peak_bytes="+Process.GetCurrentProcess().PeakWorkingSet64
        }, Encoding.UTF8);
        BeginInvoke(new Action(Close));
    }
}
