// Offline Windows host for the same single-game UI used by the browser edition.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed partial class LiteWindow : Form
{
    const string Origin = "https://lite.invalid/";
    const string Page = Origin + "index.html";
    static readonly Dictionary<string, string> Assets = new Dictionary<string, string> {
        {Page, "index.html"},
        {Origin + "components/rl_lite/lite.css", "lite.css"},
        {Origin + "components/rl_lite/ledger.js", "ledger.js"},
        {Origin + "components/rl_lite/motion.js", "motion.js"},
        {Origin + "components/rl_lite/digits.js", "digits.js"},
        {Origin + "components/rl_lite/score.js", "score.js"},
        {Origin + "components/rl_lite/lite.js", "lite.js"}
    };
    static readonly Regex Command = new Regex(@"\A(convert|measure)/([0-9a-f]{32})/([0-9a-f]{40})\z");
    readonly string root;
    readonly WebView2 view = new WebView2();
    CoreWebView2Environment environment;
    CancellationTokenSource conversion;
    Task worker;
    string token;
    bool leaving, done, opened;
    Func<bool> discard;

    [STAThread]
    public static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        string root = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, @"..\..\.."));
        using (var window = new LiteWindow(root)) Application.Run(window);
    }

    internal LiteWindow(string path)
    {
        root = path;
        Text = "羽迹 · 单局复盘";
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(1220, 820);
        MinimumSize = new Size(580, 520);
        view.Dock = DockStyle.Fill;
        view.AllowExternalDrop = true;
        Controls.Add(view);
        discard = () => MessageBox.Show(this, "本局还有未保存的记录。确定放弃并退出吗？", Text,
            MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) == DialogResult.Yes;
        FormClosing += ConfirmExit;
        Shown += Start;
    }

    async void Start(object sender, EventArgs args)
    {
        try
        {
            var options = new CoreWebView2EnvironmentOptions();
            options.AdditionalBrowserArguments =
                "--disable-background-networking --disable-component-update --disable-sync --no-first-run " +
                "--no-proxy-server --host-resolver-rules=\"MAP * ~NOTFOUND\"";
            string profile = Path.Combine(root, ".local", "lite-browser");
            Directory.CreateDirectory(profile);
            environment = await CoreWebView2Environment.CreateAsync(null, profile, options);
            if (done) return;
            var settings = environment.CreateCoreWebView2ControllerOptions();
            settings.IsInPrivateModeEnabled = true;
            await view.EnsureCoreWebView2Async(environment, settings);
            if (done) return;
            var web = view.CoreWebView2;
            web.Settings.AreHostObjectsAllowed = false;
            web.Settings.AreDevToolsEnabled = false;
            web.Settings.AreBrowserAcceleratorKeysEnabled = false;
            web.Settings.AreDefaultContextMenusEnabled = false;
            web.Settings.IsGeneralAutofillEnabled = false;
            web.Settings.IsPasswordAutosaveEnabled = false;
            web.NavigationStarting += (s, e) => {
                e.Cancel = opened || e.Uri != Page;
                if (!e.Cancel) opened = true;
            };
            web.FrameNavigationStarting += (s, e) => e.Cancel = true;
            web.NewWindowRequested += (s, e) => e.Handled = true;
            web.LaunchingExternalUriScheme += (s, e) => e.Cancel = true;
            web.PermissionRequested += (s, e) => {
                bool repeat = e.PermissionKind == CoreWebView2PermissionKind.MultipleAutomaticDownloads &&
                              web.Source == Page && (e.Uri == Origin || e.Uri == Page);
                e.State = repeat ? CoreWebView2PermissionState.Allow : CoreWebView2PermissionState.Deny;
                e.SavesInProfile = false;
            };
            web.DownloadStarting += (s, e) => {
                var download = e.DownloadOperation;
                e.Cancel = web.Source != Page || !download.Uri.StartsWith("blob:" + Origin, StringComparison.Ordinal) ||
                           (download.MimeType != "application/json" && download.MimeType != "text/plain");
            };
            web.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All,
                                              CoreWebView2WebResourceRequestSourceKinds.All);
            web.WebResourceRequested += Serve;
            web.WebMessageReceived += Receive;
            web.Navigate(Page);
        }
        catch (Exception)
        {
            if (done) return;
            MessageBox.Show(this, "请检查本机 WebView2 运行时，或直接打开羽迹简版.html。", Text);
            done = true;
            Close();
        }
    }

    void Serve(object sender, CoreWebView2WebResourceRequestedEventArgs e)
    {
        string name;
        if (e.Request.Method == "GET" && Assets.TryGetValue(e.Request.Uri, out name))
        {
            Stream resource = Assembly.GetExecutingAssembly().GetManifestResourceStream(name);
            if (resource != null)
            {
                string type = name == "index.html" ? "text/html" :
                    name == "lite.css" ? "text/css" : "text/javascript";
                e.Response = environment.CreateWebResourceResponse(resource, 200, "OK",
                    "Cache-Control: no-store\r\nContent-Type: " + type + "; charset=utf-8");
                return;
            }
        }
        e.Response = environment.CreateWebResourceResponse(null, 403, "Forbidden", "Cache-Control: no-store");
    }

    void Reply(string message)
    {
        if (!done && view.CoreWebView2.Source == Page) view.CoreWebView2.PostWebMessageAsString(message);
    }

    void Receive(object sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        if (done || e.Source != Page || view.CoreWebView2.Source != Page) return;
        string request;
        try { request = e.TryGetWebMessageAsString(); }
        catch (Exception) { return; }
        if (String.IsNullOrEmpty(request) || request.Length > 100) return;
        if (conversion != null && request == "cancel/" + token)
        {
            conversion.Cancel();
            return;
        }
        Match m = Command.Match(request);
        if (!m.Success) return;
        string id = m.Groups[2].Value;
        try
        {
            var files = e.AdditionalObjects;
            var file = files != null && files.Count == 1 ? files[0] as CoreWebView2File : null;
            if (leaving || file == null || conversion != null)
            {
                Reply("failed/" + id);
                return;
            }
            worker = ProcessFile(file.Path, id, m.Groups[3].Value, m.Groups[1].Value == "convert");
        }
        catch (Exception) { Reply("failed/" + id); }
    }

    async Task ProcessFile(string path, string id, string key, bool convert)
    {
        var job = new CancellationTokenSource();
        conversion = job;
        token = id;
        try
        {
            IProgress<int> progress = new Progress<int>(value => {
                if (conversion == job && !job.IsCancellationRequested)
                    Reply("progress/" + id + "/" + value.ToString(CultureInfo.InvariantCulture));
            });
            var result = await Task.Run(() => {
                if (!convert)
                {
                    var info = LitePreview.Inspect(root, path, key, job.Token);
                    return Tuple.Create(info.Item2 ? "align" : "length", info.Item1);
                }
                string output = LitePreview.Convert(root, path, key, job.Token, progress.Report);
                return Tuple.Create(output, LitePreview.VideoMilliseconds(root, output, job.Token));
            });
            job.Token.ThrowIfCancellationRequested();
            if (done || view.CoreWebView2.Source != Page) return;
            string durationText = result.Item2.ToString(CultureInfo.InvariantCulture);
            if (!convert) Reply(result.Item1 + "/" + id + "/" + durationText);
            else
            {
                var permission = CoreWebView2FileSystemHandlePermission.ReadOnly;
                var handle = environment.CreateWebFileSystemFileHandle(result.Item1, permission);
                view.CoreWebView2.PostWebMessageAsJson("\"ready/" + id + "/" + durationText + "\"",
                    new List<object> { handle });
            }
        }
        catch (Exception) { Reply((job.IsCancellationRequested ? "cancelled/" : "failed/") + id); }
        finally
        {
            token = null;
            conversion = null;
            job.Dispose();
        }
    }

    async void ConfirmExit(object sender, FormClosingEventArgs e)
    {
        if (done) return;
        e.Cancel = true;
        if (leaving) return;
        leaving = true;
        view.Enabled = false;
        await Task.Yield();
        bool warn = opened;
        try
        {
            if (opened) warn = await view.ExecuteScriptAsync("window.rallyDirty && !window.rallyDirty()") != "true";
        }
        catch (Exception) { warn = true; }
        if (warn && !discard())
        {
            leaving = false;
            view.Enabled = true;
            return;
        }
        done = true;
        if (conversion != null) conversion.Cancel();
        if (worker != null) await worker;
        Close();
    }
}
