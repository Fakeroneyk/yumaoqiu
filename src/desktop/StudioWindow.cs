using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

// Private browsing still leaves profile metadata. Reuse one stable name per
// simultaneous window, reserving it until the WebView2 controller is disposed.
internal sealed class BrowserSlot : IDisposable
{
    readonly System.Threading.EventWaitHandle lease;
    internal readonly string Name;

    internal BrowserSlot(string folder)
    {
        string key;
        using (var hash = System.Security.Cryptography.SHA256.Create())
            key = BitConverter.ToString(hash.ComputeHash(System.Text.Encoding.UTF8.GetBytes(
                  Path.GetFullPath(folder).ToUpperInvariant())));
        for (int n = 0; n < 256; n++)
        {
            bool created;
            Name = "RallyLens-" + n.ToString(System.Globalization.CultureInfo.InvariantCulture);
            var handle = new System.Threading.EventWaitHandle(false, System.Threading.EventResetMode.ManualReset,
                          @"Local\" + key + "-" + Name, out created);
            if (created) { lease = handle; return; }
            handle.Dispose();
        }
        throw new IOException();
    }

    public void Dispose() { lease.Dispose(); }
}

internal sealed class StudioWindow : Form
{
    readonly string profile, work;
    readonly bool diagnose;
    readonly WebView2 view = new WebView2();
    readonly Timer watchdog = new Timer { Interval = 200 };
    readonly Stopwatch elapsed = new Stopwatch();
    CoreWebView2Environment environment;
    CoreClient client;
    BrowserSlot slot;
    StatusReply previous;
    string failure;
    bool ended, ready, opened, waitingForUi;
    long handshakeDeadline = 25000, requestDeadline;

    internal static int Run(string profile, string work, bool diagnose)
    {
        string code;
        using (var window = new StudioWindow(profile, work, diagnose))
        {
            System.Threading.ThreadExceptionEventHandler handler =
                delegate { window.Finish("WEBVIEW"); };
            Application.ThreadException += handler;
            try { Application.Run(window); }
            finally { Application.ThreadException -= handler; }
            code = window.failure;
            if (code == null && diagnose)
            {
                if (!window.ready) code = "CHANNEL";
                else
                {
                    var state = window.previous;
                    AppDiagnostics.Ready(state.ArchiveId, state.ReadOnly, state.RecordingCount);
                }
            }
        }
        if (code == null) return 0;
        AppDiagnostics.Error(code);
        return 1;
    }

    StudioWindow(string profile, string work, bool diagnose)
    {
        this.profile = profile;
        this.work = work;
        this.diagnose = diagnose;
        Text = "羽迹 RallyLens";
        Font = SystemFonts.MessageBoxFont;
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(1120, 740);
        MinimumSize = new Size(360, 440);
        if (diagnose) { ShowInTaskbar = false; Opacity = 0; }
        view.Dock = DockStyle.Fill;
        view.AllowExternalDrop = false;
        Controls.Add(view);
        Shown += StartStudio;
        watchdog.Tick += delegate {
            if (ended) return;
            if (Expired()) Finish("TIMEOUT");
            else if (client != null && !client.IsRunning) Finish("CORE");
        };
    }

    bool Expired()
    {
        long now = elapsed.ElapsedMilliseconds;
        return (handshakeDeadline != 0 && now >= handshakeDeadline) ||
               (requestDeadline != 0 && now >= requestDeadline);
    }

    async void StartStudio(object sender, EventArgs args)
    {
        elapsed.Start();
        watchdog.Start();
        try { client = new CoreClient(work); }
        catch (Exception) { Finish("CORE"); return; }
        try
        {
            var options = new CoreWebView2EnvironmentOptions();
            options.AdditionalBrowserArguments =
                "--disable-background-networking --disable-component-update --disable-sync --no-first-run " +
                "--no-proxy-server --host-resolver-rules=\"MAP * ~NOTFOUND\"";
            environment = await CoreWebView2Environment.CreateAsync(null, profile, options);
            if (ended) return;
            var controller = environment.CreateCoreWebView2ControllerOptions();
            controller.IsInPrivateModeEnabled = true;
            slot = new BrowserSlot(profile);
            controller.ProfileName = slot.Name;
            await view.EnsureCoreWebView2Async(environment, controller);
            if (ended) return;
            var browser = view.CoreWebView2;
            browser.Settings.AreHostObjectsAllowed = false;
            browser.Settings.AreDevToolsEnabled = false;
            browser.Settings.AreDefaultContextMenusEnabled = false;
            browser.Settings.AreDefaultScriptDialogsEnabled = false;
            browser.Settings.AreBrowserAcceleratorKeysEnabled = false;
            browser.Settings.IsBuiltInErrorPageEnabled = false;
            browser.Settings.IsGeneralAutofillEnabled = false;
            browser.Settings.IsPasswordAutosaveEnabled = false;
            browser.Settings.IsWebMessageEnabled = true;
            browser.NavigationStarting += (s,e) => {
                e.Cancel = opened || e.Uri != DesktopProtocol.Origin;
                if (!e.Cancel) opened = true;
            };
            browser.FrameNavigationStarting += (s,e) => e.Cancel = true;
            browser.NewWindowRequested += (s,e) => e.Handled = true;
            browser.LaunchingExternalUriScheme += (s,e) => e.Cancel = true;
            browser.DownloadStarting += (s,e) => e.Cancel = true;
            browser.PermissionRequested += (s,e) => e.State = CoreWebView2PermissionState.Deny;
            browser.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All,
                                                   CoreWebView2WebResourceRequestSourceKinds.All);
            browser.WebResourceRequested += Serve;
            browser.WebMessageReceived += Receive;
            browser.ProcessFailed += (s,e) => Finish("WEBVIEW");
            browser.Navigate(DesktopProtocol.Origin);
        }
        catch (WebView2RuntimeNotFoundException) { Finish("RUNTIME"); }
        catch (Exception) { Finish("WEBVIEW"); }
    }

    void Serve(object sender, CoreWebView2WebResourceRequestedEventArgs e)
    {
        var request = e.Request;
        var name = DesktopProtocol.Asset(request.Method, request.Uri);
        if (ended || name == null)
        {
            e.Response = environment.CreateWebResourceResponse(null, 403, "Forbidden", "Cache-Control: no-store");
            return;
        }
        Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(name);
        if (stream == null)
        {
            e.Response = environment.CreateWebResourceResponse(null, 404, "Not Found", "Cache-Control: no-store");
            Finish("RESOURCE");
            return;
        }
        string mime = name == "index.html" ? "text/html" : name == "app.js" ? "text/javascript" : "text/css";
        e.Response = environment.CreateWebResourceResponse(stream, 200, "OK",
            "Content-Type: " + mime + "; charset=utf-8\r\nCache-Control: no-store\r\n" +
            "X-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\n" +
            "Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; " +
            "base-uri 'none'; frame-ancestors 'none'; form-action 'none'; worker-src 'none'");
    }

    async void Receive(object sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        if (ended || !opened) return;
        string message;
        try { message = e.TryGetWebMessageAsString(); }
        catch (ArgumentException) { return; }
        var browser = view.CoreWebView2;
        if (!DesktopProtocol.Accepts(e.Source, browser.Source, message)) return;
        if (Expired()) { Finish("TIMEOUT"); return; }
        if (message == "ui.ready")
        {
            if (!waitingForUi || ready) return;
            if (!client.IsRunning) { Finish("CORE"); return; }
            waitingForUi = false;
            handshakeDeadline = 0;
            ready = true;
            if (diagnose) Finish(null);
            return;
        }
        if (requestDeadline != 0 || waitingForUi) return;
        requestDeadline = elapsed.ElapsedMilliseconds + 8000;
        try
        {
            var reply = await Task.Run(() => client.Query());
            if (ended) return;
            if (Expired()) { Finish("TIMEOUT"); return; }
            requestDeadline = 0;
            if (browser.Source != DesktopProtocol.Origin || !client.IsRunning)
            {
                Finish("CHANNEL");
                return;
            }
            if (!reply.Ok)
            {
                if (diagnose) { Finish("ARCHIVE"); return; }
                // The caller can explicitly retry BUSY or NO_SPACE in the displayed UI.
                handshakeDeadline = 0;
            }
            else
            {
                if (previous != null &&
                    (reply.ArchiveId != previous.ArchiveId || reply.Revision < previous.Revision))
                {
                    Finish("CHANNEL");
                    return;
                }
                previous = reply;
                waitingForUi = !ready;
                if (!ready && handshakeDeadline == 0) handshakeDeadline = elapsed.ElapsedMilliseconds + 8000;
            }
            browser.PostWebMessageAsJson(reply.Json);
        }
        catch (Exception) { Finish("CHANNEL"); }
    }

    void Finish(string code)
    {
        if (ended) return;
        ended = true;
        failure = code;
        watchdog.Stop();
        // WebView2 events must return before the controller is disposed.
        BeginInvoke(new Action(Close));
    }

    protected override void OnFormClosed(FormClosedEventArgs e)
    {
        ended = true;
        base.OnFormClosed(e);
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            ended = true;
            watchdog.Dispose();
            if (client != null) client.Dispose();
        }
        base.Dispose(disposing);
        if (disposing && slot != null) slot.Dispose();
    }
}
