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

internal sealed partial class StudioWindow : Form
{
    readonly string profile, work;
    readonly bool diagnose;
    readonly WebView2 view = new WebView2();
    readonly Timer watchdog = new Timer { Interval = 200 };
    readonly Stopwatch elapsed = new Stopwatch();
    readonly QualityExit qualityExit = new QualityExit();
    QualityExitConfirmation exitPrompt;
    CoreWebView2Environment environment;
    CoreClient client;
    BrowserSlot slot;
    PrivacySession privacy;
    ImportController imports;
    CameraController camera;
    long nextPrivacyCheck, refreshDeadline;
    bool archiveAvailable, refreshQueued;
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
            if (playback != null) playback.Tick();
            ReviewTick();
            if (ended) return;
            if (Expired()) Finish("TIMEOUT");
            else if (client != null && !client.IsRunning) Finish("CORE");
            else if (refreshQueued && review == null && playback == null && requestDeadline == 0 && imports != null && !imports.Busy &&
                     (camera == null || !camera.Pending))
            {
                refreshQueued = false;
                RefreshArchive();
            }
            else if (refreshQueued && review == null && elapsed.ElapsedMilliseconds >= refreshDeadline)
            {
                // A delayed list still owns the pipe. A refresh must not hang
                // indefinitely, or open a second writer to the same archive.
                refreshQueued = false;
                if (privacy != null) privacy.OnRefresh();
                if (Trusted()) view.CoreWebView2.PostWebMessageAsJson(
                    "{\"id\":\"" + Guid.NewGuid().ToString("N") +
                    "\",\"ok\":false,\"error\":\"BUSY\",\"retry\":true,\"hint\":\"busy\"}");
            }
            else if (privacy != null && elapsed.ElapsedMilliseconds >= nextPrivacyCheck)
            {
                nextPrivacyCheck = elapsed.ElapsedMilliseconds + 1000;
                privacy.Poll(false);
            }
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
            if (!ended && playback != null) ServeSample(e);
            else Forbidden(e);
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
            "Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; media-src 'self'; " +
            "base-uri 'none'; frame-ancestors 'none'; form-action 'none'; worker-src 'none'");
    }

    bool Trusted()
    {
        return !ended && ready && client.IsRunning &&
               view.CoreWebView2.Source == DesktopProtocol.Origin;
    }

    void OpenPrivacy()
    {
        var policy = PrivacyPolicy.Open(work, previous.ArchiveId, previous.ReadOnly);
        privacy = new PrivacySession(this, policy, previous.ReadOnly, diagnose,
            () => Trusted() && archiveAvailable,
            delegate(string json) {
                if (Trusted()) view.CoreWebView2.PostWebMessageAsJson(json);
            });
        privacy.Poll(true);
        if (diagnose)
        {
            AppDiagnostics.Protection(policy.Inspect());
            Finish(null);
            return;
        }
        imports = new ImportController(client.Library, () => NativePicker.Choose(this),
            () => Trusted() && archiveAvailable,
            json => view.CoreWebView2.PostWebMessageAsJson(json),
            waiting => requestDeadline = waiting ? elapsed.ElapsedMilliseconds + 15000 : 0,
            () => Finish("CHANNEL"), client.History);
        camera = new CameraController(client, imports, () => Trusted() && archiveAvailable,
            json => view.CoreWebView2.PostWebMessageAsJson(json), () => Finish("CHANNEL"));
        InspectPending();
        imports.Open(previous);
    }

    void Receive(object sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        if (ended || !opened) return;
        string message;
        try { message = e.TryGetWebMessageAsString(); }
        catch (ArgumentException) { return; }
        var browser = view.CoreWebView2;
        if (Expired()) { Finish("TIMEOUT"); return; }
        var lookup = CameraAction.Parse(message);
        if (lookup != null)
        {
            if (camera != null && e.Source == DesktopProtocol.Origin && Trusted())
                camera.Handle(lookup, refreshQueued || playback != null || review != null || requestDeadline != 0);
            return;
        }
        // The camera dialog owns this connection until its worker has drained.
        // Privacy and explicit archive refresh remain reachable during a read.
        if (camera != null && camera.Open && message != "archive.status" &&
            message != "privacy.inspect" && message != "privacy.set:on" && message != "privacy.set:off")
            return;
        var quality = QualityAction.Parse(message);
        if (quality != null)
        {
            if (e.Source == DesktopProtocol.Origin && SampleActive()) HandleReview(quality);
            return;
        }
        var sample = SampleAction.Parse(message);
        if (sample != null)
        {
            if (e.Source == DesktopProtocol.Origin && Trusted())
            {
                if (review != null)
                {
                    if (sample.Kind != "library.frame") CancelReview();
                    return;
                }
                HandleSample(sample);
                // A draft can outlive the sample, its inspection and even an
                // archive refresh. Arm only after the host grants a sample.
                if (sample.Kind == "library.sample" && playback != null && playback.Sequence == sample.Sequence)
                    qualityExit.Arm();
            }
            return;
        }
        if (!DesktopProtocol.Accepts(e.Source, browser.Source, message)) return;
        if (message == "ui.ready")
        {
            if (!waitingForUi || ready) return;
            if (!client.IsRunning) { Finish("CORE"); return; }
            waitingForUi = false;
            handshakeDeadline = 0;
            ready = true;
            try { OpenPrivacy(); }
            catch (Exception) { Finish("ARCHIVE"); }
            return;
        }
        if (DesktopProtocol.LibraryAction(message))
        {
            if (review != null) { CancelReview(); return; }
            if (playback != null)
            {
                // No second reader. Drop the inspected row before draining a
                // final close, then deliver the requested action on the UI.
                if (!refreshQueued && imports.DeferDuringPlayback(message, ref afterPlayback))
                    playback.Cancel(null);
                return;
            }
            // An archive refresh also sets a deadline. It owns the pipe
            // outside the controller, so don't dispatch from the old list.
            if (requestDeadline != 0 && (imports == null || !imports.Busy)) return;
            if (ready && imports != null && (requestDeadline == 0 ||
                DesktopProtocol.AllowedDuringRequest(message, imports.SourceRunning)))
                imports.Handle(message);
            return;
        }
        if (message != "archive.status")
        {
            if (ready && privacy != null)
            {
                if ((review != null || requestDeadline != 0 || (imports != null && imports.Listing) ||
                     (camera != null && camera.Pending)) &&
                    message == "privacy.set:off") privacy.Poll(true);
                else privacy.Handle(message);
            }
            return;
        }
        if (review != null) CancelReview();
        if (camera != null) camera.Dismiss();
        if (imports != null) imports.DismissHistory();
        if (playback != null)
        {
            imports.DismissInspection(0);
            afterPlayback = null;
            playback.Cancel(null);
        }
        if (review != null || playback != null || (imports != null && imports.Busy) || (camera != null && camera.Pending))
        {
            if (!refreshQueued) refreshDeadline = elapsed.ElapsedMilliseconds + 8000;
            refreshQueued = true;
            return;
        }
        if (requestDeadline != 0 || waitingForUi) return;
        RefreshArchive();
    }

    async void RefreshArchive()
    {
        var browser = view.CoreWebView2;
        if (privacy != null) privacy.OnRefresh();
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
                archiveAvailable = false;
                if (privacy != null) privacy.Handle("privacy.set:on");
                if (diagnose) { Finish("ARCHIVE"); return; }
                // The caller can explicitly retry BUSY or NO_SPACE in the displayed UI.
                handshakeDeadline = 0;
            }
            else
            {
                if (previous != null &&
                    (reply.ArchiveId != previous.ArchiveId || reply.Revision < previous.Revision ||
                     reply.ReadOnly != previous.ReadOnly))
                {
                    Finish("CHANNEL");
                    return;
                }
                previous = reply;
                archiveAvailable = true;
                waitingForUi = !ready;
                if (!ready && handshakeDeadline == 0) handshakeDeadline = elapsed.ElapsedMilliseconds + 8000;
            }
            browser.PostWebMessageAsJson(reply.Json);
            if (privacy != null) privacy.Poll(true);
            if (reply.Ok && imports != null)
            {
                InspectPending();
                imports.Open(reply);
            }
        }
        catch (Exception) { Finish("CHANNEL"); }
    }

    void Finish(string code)
    {
        if (ended) return;
        ended = true;
        failure = code;
        watchdog.Stop();
        if (camera != null) camera.Dispose();
        CancelExitPrompt();
        if (playback != null) playback.Cancel(null);
        if (privacy != null) privacy.Dispose();
        // WebView2 events must return before the controller is disposed.
        BeginInvoke(new Action(Close));
    }

    async Task<string> ReadQualityFlag()
    {
        // Only a boolean may leave the top-level document. No names, draft
        // values, media references or caller-supplied strings enter this script.
        if (!Trusted()) return null;
        var result = await view.ExecuteScriptAsync(
            "(()=>{const d=document.documentElement.dataset.qualityDirty;" +
            "return d==='true'?true:d==='false'?false:null})()");
        if (!Trusted()) return null;
        return qualityPending && result == "false" ? "pending" : result;
    }

    bool CanCheckExit()
    {
        return !ended && !Disposing && !IsDisposed && IsHandleCreated;
    }

    void CancelExitPrompt()
    {
        CancelReview(true);
        if (exitPrompt != null && !exitPrompt.IsDisposed) exitPrompt.DialogResult = DialogResult.Cancel;
    }

    bool ConfirmExit(bool dirty)
    {
        using (exitPrompt = new QualityExitConfirmation(this, dirty, qualityPending, qualityExit.PendingOnly))
        {
            try { return exitPrompt.ShowDialog(this) == DialogResult.Yes; }
            finally { exitPrompt = null; }
        }
    }

    async void RequestExit()
    {
        bool enabled = view.Enabled, focused = view.ContainsFocus;
        try
        {
            // Do not accept another edit between the snapshot and Close().
            view.Enabled = false;
            await qualityExit.Check(ReadQualityFlag, CanCheckExit, ConfirmExit, Close);
        }
        finally
        {
            // A cancelled native prompt or a veto in FormClosing is reversible.
            if (CanCheckExit())
            {
                view.Enabled = enabled;
                if (focused && enabled) view.Focus();
            }
        }
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (!e.Cancel && CanCheckExit() && review != null && e.CloseReason == CloseReason.UserClosing)
        {
            // A close during review is cancellation, never approval. Once the
            // write has started let the pipe drain before another exit request.
            e.Cancel = true;
            CancelReview();
            return;
        }
        if (!e.Cancel && CanCheckExit() && qualityExit.Defer(e.CloseReason))
        {
            e.Cancel = true;
            if (!qualityExit.Pending) RequestExit();
            return;
        }
        base.OnFormClosing(e);
        if (e.Cancel) return;
        if (camera != null) camera.Dispose();
        CancelExitPrompt();
        if (playback != null) playback.Cancel(null);
        if (privacy != null) privacy.Dispose();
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
            if (camera != null) camera.Dispose();
            CancelExitPrompt();
            if (playback != null) playback.Cancel(null);
            if (privacy != null) privacy.Dispose();
            if (client != null) client.Dispose();
        }
        base.Dispose(disposing);
        if (disposing && slot != null) slot.Dispose();
    }
}

// UI-thread only. Closing after an approval re-enters OnFormClosing exactly
// once. A second request during evaluation, or even during a modal prompt,
// must not get the same permit.
internal sealed class QualityExit
{
    bool armed, permit;
    internal bool Pending { get; private set; }
    internal bool PendingOnly { get; private set; }

    internal void Arm() { armed = true; }

    internal bool Defer(CloseReason reason)
    {
        if (!armed || reason != CloseReason.UserClosing) return false;
        if (!permit) return true;
        permit = false;
        return false;
    }

    static async Task<string> Read(Func<Task<string>> query)
    {
        // Also observe failures of a query that lost the timeout race.
        try { return await query(); }
        catch (Exception) { return null; }
    }

    internal async Task Check(Func<Task<string>> query, Func<bool> active,
                              Func<bool,bool> confirm, Action close)
    {
        const int timeout = 3000;
        if (Pending) return;
        Pending = true;
        try
        {
            // Leave WM_CLOSE before asking the renderer. Leave any WebView
            // callback before opening a modal dialog or disposing the control.
            await Task.Yield();
            if (!active()) return;
            var watch = Stopwatch.StartNew();
            var deadline = Task.Delay(timeout);
            var request = Read(query);
            var completed = await Task.WhenAny(request, deadline);
            await Task.Yield();
            if (!active()) return;
            // The UI thread itself may have stalled after the renderer replied.
            string result = completed == request && watch.ElapsedMilliseconds < timeout ? await request : null;
            if (result != "false")
            {
                PendingOnly = result == "pending";
                try { if (!confirm(result == "true")) return; }
                catch (Exception) { return; }
            }
            if (!active()) return;
            permit = true;
            close();
        }
        finally { Pending = PendingOnly = permit = false; }
    }
}

internal sealed class QualityExitConfirmation : Form
{
    internal QualityExitConfirmation(Form owner, bool dirty, bool pending = false, bool pendingOnly = false)
    {
        Name = "QualityExitConfirmation";
        Text = "退出羽迹？";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = MinimizeBox = ShowInTaskbar = false;
        StartPosition = FormStartPosition.CenterParent;
        Opacity = owner.Opacity;
        AutoScaleMode = AutoScaleMode.Font;
        Font = SystemFonts.MessageBoxFont;
        AutoSize = true;
        AutoSizeMode = AutoSizeMode.GrowAndShrink;
        Padding = new Padding(18);
        var body = new TableLayoutPanel {
            AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink, Dock = DockStyle.Fill,
            ColumnCount = 1, RowCount = 2
        };
        body.Controls.Add(new Label {
            AutoSize = true, MaximumSize = new Size(360, 0), Margin = new Padding(0, 0, 0, 18),
            Text = pendingOnly ? "有一笔拍摄核对待查。退出会保留记录，重新打开羽迹后可查证。" :
                   (pending ? "有一笔拍摄核对待查。退出后记录保留，可重开查证。\r\n\r\n" : "") +
                   (dirty ? "本窗口有尚未保存的拍摄核对。" : pending ? "请检查本窗口是否还有草稿。" :
                    "未能确认本窗口是否有尚未保存的拍摄核对。") +
                   "\r\n\r\n退出后将丢失本窗口所有未保存的核对结果。"
        }, 0, 0);
        var buttons = new FlowLayoutPanel {
            AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink, WrapContents = false,
            Margin = Padding.Empty, Anchor = AnchorStyles.Right
        };
        var keep = new Button {
            Name = "KeepQualityDrafts", Text = "取消退出", DialogResult = DialogResult.Cancel,
            AutoSize = true, Padding = new Padding(8, 4, 8, 4), TabIndex = 0
        };
        buttons.Controls.Add(keep);
        buttons.Controls.Add(new Button {
            Name = "DiscardQualityDrafts", Text = pendingOnly ? "保留待查并退出" : "放弃并退出", DialogResult = DialogResult.Yes,
            AutoSize = true, Padding = new Padding(8, 4, 8, 4), TabIndex = 1
        });
        body.Controls.Add(buttons, 0, 1);
        Controls.Add(body);
        AcceptButton = CancelButton = keep;
        Shown += delegate { keep.Focus(); };
    }
}

// Bound once to a verified archive. The page can request a native decision,
// but it can never supply one. All callbacks here run on the WinForms thread.
internal sealed class PrivacySession : IDisposable
{
    readonly Form owner;
    readonly PrivacyPolicy policy;
    readonly bool readOnly, diagnose;
    readonly Func<bool> active;
    readonly Action<string> publish;
    PrivacySnapshot last, confirming;
    PrivacyConfirmation prompt;
    long operation;
    bool relaxing, tightening, closed;

    internal PrivacySession(Form owner, PrivacyPolicy policy, bool readOnly, bool diagnose,
                            Func<bool> active, Action<string> publish)
    {
        this.owner = owner;
        this.policy = policy;
        this.readOnly = readOnly;
        this.diagnose = diagnose;
        this.active = active;
        this.publish = publish;
    }

    PrivacySnapshot Fault()
    {
        return PrivacySnapshot.Fault(last == null ? 0 : last.Generation);
    }

    PrivacySnapshot Current()
    {
        if (closed || !active()) return Fault();
        try
        {
            var status = DesktopProtocol.Protection(policy.Inspect());
            if (last != null && (status.Generation < last.Generation ||
                (status.Generation == last.Generation && last.Enabled && !status.Enabled)))
                return Fault();
            if (readOnly || diagnose) status.CanRelax = false;
            return status;
        }
        catch (Exception) { return Fault(); }
    }

    void CancelPrompt()
    {
        if (prompt != null && !prompt.IsDisposed) prompt.DialogResult = DialogResult.Cancel;
    }

    void Report(PrivacySnapshot status, bool force)
    {
        if (closed) return;
        if (prompt != null && !status.SameState(confirming)) CancelPrompt();
        if (!force && status.SameState(last)) return;
        last = status;
        publish(status.Json);
    }

    internal void Poll(bool force)
    {
        if (!closed) Report(Current(), force);
    }

    internal void OnRefresh()
    {
        // A pending native decision belongs to the previously displayed revision.
        if (relaxing) Handle("privacy.set:on");
    }

    internal void Handle(string command)
    {
        if (closed) return;
        if (command == "privacy.inspect") { Poll(true); return; }
        if (command == "privacy.set:on")
        {
            if (tightening) { Poll(true); return; }
            tightening = true;
            relaxing = false;
            long ticket = ++operation;
            CancelPrompt();
            // TightenAsync revokes any outstanding approval before its first await.
            Change(ticket, false);
            return;
        }
        if (command != "privacy.set:off" || relaxing) return;
        var state = Current();
        if (readOnly || diagnose || tightening || !state.CanRelax ||
            !state.SameState(last) || state.Notice == "failed")
        {
            if (state.Saved && !state.Pending) state.Notice = "denied";
            Report(state, true);
            return;
        }
        relaxing = true;
        long queued = ++operation;
        // Never run a modal message loop inside WebMessageReceived.
        owner.BeginInvoke(new Action(delegate {
            if (closed || queued != operation) return;
            var next = Current();
            if (!next.SameState(state) || next.Notice == "failed")
            {
                relaxing = false;
                Report(next, true);
                return;
            }
            Change(queued, true);
        }));
    }

    bool Confirm(long ticket)
    {
        if (closed || operation != ticket || diagnose || readOnly || !active()) return false;
        confirming = Current();
        if (!confirming.Pending || !confirming.Enabled || confirming.Notice == "failed") return false;
        Report(confirming, true);
        using (prompt = new PrivacyConfirmation(owner))
        {
            try
            {
                return prompt.ShowDialog(owner) == DialogResult.Yes && !closed &&
                       ticket == operation && active() && Current().SameState(confirming);
            }
            finally { prompt = null; confirming = null; }
        }
    }

    async void Change(long ticket, bool relax)
    {
        try
        {
            var task = relax ? policy.RelaxAsync(() => Confirm(ticket)) : policy.TightenAsync();
            if (!task.IsCompleted && operation == ticket) Poll(true);
            var result = await task;
            if (closed || operation != ticket) return;
            var status = Current();
            var outcome = DesktopProtocol.Protection(result);
            if (status.Saved && !status.Pending && status.SameState(outcome)) status.Notice = outcome.Notice;
            Report(status, true);
        }
        catch (Exception)
        {
            if (!closed && operation == ticket) Report(Fault(), true);
        }
        finally
        {
            if (operation == ticket) relaxing = tightening = false;
        }
    }

    public void Dispose()
    {
        if (closed) return;
        closed = true;
        operation++;
        CancelPrompt();
        policy.Dispose();
    }
}

internal sealed class PrivacyConfirmation : Form
{
    internal PrivacyConfirmation(Form owner)
    {
        Name = "PrivacyConfirmation";
        Text = "关闭本次会话的隐私保护？";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = MinimizeBox = ShowInTaskbar = false;
        StartPosition = FormStartPosition.CenterParent;
        Opacity = owner.Opacity;
        AutoScaleMode = AutoScaleMode.Font;
        Font = SystemFonts.MessageBoxFont;
        AutoSize = true;
        AutoSizeMode = AutoSizeMode.GrowAndShrink;
        Padding = new Padding(18);
        var body = new TableLayoutPanel {
            AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink, Dock = DockStyle.Fill,
            ColumnCount = 1, RowCount = 2
        };
        body.Controls.Add(new Label {
            AutoSize = true, MaximumSize = new Size(410, 0), Margin = new Padding(0, 0, 0, 18),
            Text = "关闭仅对本档案的本次主会话生效。重新启动主窗口后会恢复保护。\r\n\r\n" +
                   "当前版本仍离线运行，不会发送数据。以后使用外部教练时，每次发送都需要另行确认，服务可能收费。\r\n\r\n" +
                   "重新开启保护会阻止新的发送，已发送的数据无法保证撤回。"
        }, 0, 0);
        var buttons = new FlowLayoutPanel {
            AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink, WrapContents = false,
            Margin = Padding.Empty, Anchor = AnchorStyles.Right
        };
        var cancel = new Button {
            Name = "CancelPrivacy", Text = "取消", DialogResult = DialogResult.Cancel,
            AutoSize = true, Padding = new Padding(8, 4, 8, 4), TabIndex = 0
        };
        var relax = new Button {
            Name = "RelaxPrivacy", Text = "本次关闭隐私保护", DialogResult = DialogResult.Yes,
            AutoSize = true, Padding = new Padding(8, 4, 8, 4), TabIndex = 1
        };
        buttons.Controls.Add(cancel);
        buttons.Controls.Add(relax);
        body.Controls.Add(buttons, 0, 1);
        Controls.Add(body);
        AcceptButton = CancelButton = cancel;
        Shown += delegate { cancel.Focus(); };
    }
}
