using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("羽迹 RallyLens")]
[assembly: AssemblyProduct("羽迹 RallyLens")]
[assembly: AssemblyVersion("0.2.0.0")]
[assembly: AssemblyFileVersion("0.2.0.0")]

internal static class Program
{
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetDefaultDllDirectories(uint flags);

    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length > 1 || (args.Length == 1 && args[0] != "--diagnose")) return 2;
        bool diagnose = args.Length == 1;
        AppDiagnostics.Hidden = diagnose;
        try
        {
            // Never search the working directory or PATH for native components.
            if (!SetDefaultDllDirectories(0xA00)) throw new InvalidOperationException();
            var allowed = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
                "SystemRoot", "WINDIR", "SystemDrive", "USERPROFILE", "LOCALAPPDATA",
                "APPDATA", "TEMP", "TMP", "ProgramFiles", "ProgramFiles(x86)",
                "ProgramW6432", "ProgramData", "ALLUSERSPROFILE", "PROCESSOR_ARCHITECTURE",
                "NUMBER_OF_PROCESSORS", "SESSIONNAME", "COMPUTERNAME"
            };
            foreach (DictionaryEntry pair in Environment.GetEnvironmentVariables())
            {
                var key = (string)pair.Key;
                if (!allowed.Contains(key)) Environment.SetEnvironmentVariable(key, null);
            }
            Environment.SetEnvironmentVariable("PATH", Environment.SystemDirectory);
            string home = diagnose ? Path.GetTempPath() :
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData,
                                          Environment.SpecialFolderOption.DoNotVerify);
            if (String.IsNullOrEmpty(home) || !Path.IsPathRooted(home) || home.StartsWith(@"\\"))
                throw new InvalidDataException();
            string root = LocalFolder(home, diagnose ? "RallyLens-Diagnostic" : "RallyLens");
            if (diagnose) AppDiagnostics.ReportFile = Path.Combine(root, "status.json");
            using (var files = new RuntimeFiles())
            {
                string code = files.Check();
                if (code != null)
                {
                    AppDiagnostics.Error(code);
                    return 3;
                }
                var work = LocalFolder(root, "work");
                var profile = LocalFolder(root, "browser");
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                int exit = LoadStudio(profile, work, diagnose);
                if (diagnose && exit == 0 && !AppDiagnostics.Completed)
                {
                    AppDiagnostics.Error("CHANNEL");
                    return 4;
                }
                return exit;
            }
        }
        catch (Exception)
        {
            AppDiagnostics.Error("RESOURCE");
            return 5;
        }
    }

    private static string LocalFolder(string root, string child)
    {
        var path = new DirectoryInfo(Path.Combine(root, child));
        RequireLocalPath(path, true);
        return path.FullName;
    }

    internal static void RequireLocalPath(DirectoryInfo path, bool create)
    {
        string volume = path.Root.FullName;
        if (volume.Length != 3 || volume[1] != ':') throw new InvalidDataException();
        var drive = new DriveInfo(volume);
        if (drive.DriveType != DriveType.Fixed || drive.DriveFormat != "NTFS")
            throw new InvalidDataException();
        // Check from the drive down before touching a descendant. An ancestor
        // may redirect a syntactically local location to a different volume.
        var steps = new Stack<DirectoryInfo>();
        for (var part = path; part.Parent != null; part = part.Parent) steps.Push(part);
        while (steps.Count > 0)
        {
            var dir = steps.Pop();
            if (create && !dir.Exists) dir.Create();
            var attributes = File.GetAttributes(dir.FullName);
            if ((attributes & (FileAttributes.Directory | FileAttributes.ReparsePoint)) != FileAttributes.Directory)
                throw new InvalidDataException();
        }
    }

    // Resolve the WebView2 assemblies only after validating the build's embedded inventory.
    [MethodImpl(MethodImplOptions.NoInlining)]
    private static int LoadStudio(string profile, string work, bool diagnose)
    {
        return StudioWindow.Run(profile, work, diagnose);
    }
}

internal sealed class RuntimeFiles : IDisposable
{
    private readonly List<FileStream> held = new List<FileStream>();

    internal string Check()
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        Program.RequireLocalPath(new DirectoryInfo(root), false);
        var expected = new HashSet<string>(StringComparer.Ordinal);
        var folders = new HashSet<string>(StringComparer.Ordinal);
        using (var inventory = Assembly.GetExecutingAssembly().GetManifestResourceStream("runtime.sha256"))
        using (var reader = new StreamReader(inventory, Encoding.UTF8))
        using (var sha = SHA256.Create())
        {
            string row;
            while ((row = reader.ReadLine()) != null)
            {
                if (row.Length < 67 || row.Substring(64, 2) != "  ") return "RESOURCE";
                string name = row.Substring(66).Replace('/', '\\');
                if (!expected.Add(name) || Path.IsPathRooted(name) || name.Contains("..") || name.Contains(":"))
                    return "RESOURCE";
                if (name.StartsWith("@", StringComparison.Ordinal))
                {
                    using (var asset = Assembly.GetExecutingAssembly().GetManifestResourceStream(name.Substring(1)))
                    {
                        if (asset == null) return "RESOURCE";
                        string hash = BitConverter.ToString(sha.ComputeHash(asset)).Replace("-", "");
                        if (!hash.Equals(row.Substring(0, 64), StringComparison.OrdinalIgnoreCase))
                            return "RESOURCE";
                    }
                    continue;
                }
                string full = Path.Combine(root, name);
                for (string parentName = Path.GetDirectoryName(name); !String.IsNullOrEmpty(parentName);
                     parentName = Path.GetDirectoryName(parentName))
                    folders.Add(parentName);
                string parent = root;
                string[] parts = name.Split('\\');
                for (int depth = 0; depth + 1 < parts.Length; depth++)
                {
                    parent = Path.Combine(parent, parts[depth]);
                    FileAttributes attributes;
                    try { attributes = File.GetAttributes(parent); }
                    catch (FileNotFoundException) { return parts[0] == "core" ? "CORE" : "RESOURCE"; }
                    catch (DirectoryNotFoundException) { return parts[0] == "core" ? "CORE" : "RESOURCE"; }
                    if ((attributes & (FileAttributes.Directory | FileAttributes.ReparsePoint)) != FileAttributes.Directory)
                        return "RESOURCE";
                }
                if (!File.Exists(full) && name.StartsWith(@"licenses\",StringComparison.Ordinal)) return "RESOURCE";
                if (!File.Exists(full)) return name.StartsWith("core\\", StringComparison.Ordinal) ? "CORE" : "RUNTIME";
                if ((File.GetAttributes(full) & FileAttributes.ReparsePoint) != 0) return "RESOURCE";
                var file = File.Open(full, FileMode.Open, FileAccess.Read, FileShare.Read);
                held.Add(file);
                string actual = BitConverter.ToString(sha.ComputeHash(file)).Replace("-", "");
                if (!actual.Equals(row.Substring(0, 64), StringComparison.OrdinalIgnoreCase)) return "RESOURCE";
            }
        }
        if (!expected.Contains(@"core\RallyCore.exe") || !expected.Contains("WebView2Loader.dll"))
            return "RESOURCE";
        // A second DLL or an injected plugin must not extend the validated runtime.
        expected.Add("RallyLens.exe");
        expected.Add("bundle.json");
        if (!File.Exists(Path.Combine(root, "bundle.json"))) return "RESOURCE";
        var dirs = new Stack<string>();
        dirs.Push(root);
        while (dirs.Count != 0)
        {
            string dir = dirs.Pop();
            foreach (string child in Directory.EnumerateFileSystemEntries(dir))
            {
                string name = child.Substring(root.Length);
                FileAttributes flags = File.GetAttributes(child);
                if ((flags & FileAttributes.ReparsePoint) != 0) return "RESOURCE";
                if ((flags & FileAttributes.Directory) != 0)
                {
                    if (!folders.Contains(name)) return "RESOURCE";
                    dirs.Push(child);
                }
                else if (name.StartsWith("@", StringComparison.Ordinal) || !expected.Contains(name)) return "RESOURCE";
            }
        }
        return null;
    }

    public void Dispose()
    {
        foreach (var stream in held) stream.Dispose();
    }
}

internal static class AppDiagnostics
{
    internal static bool Hidden;
    internal static string ReportFile;
    internal static bool Completed;
    private static bool failed;
    private static string protection;

    // Reuse the host parser. No paths, identifiers or tokens from the policy
    // belong in the diagnostic report.
    internal static void Protection(string snapshot)
    {
        if (!Hidden || failed) return;
        var status = DesktopProtocol.Protection(snapshot);
        protection = ",\"privacyEnabled\":" + (status.Enabled ? "true" : "false") +
                     ",\"privacySaved\":" + (status.Saved ? "true" : "false");
    }

    internal static void Ready(string archiveId, bool readOnly, int count)
    {
        if (!Hidden || failed) return;
        if (protection == null) throw new InvalidDataException();
        using (var sha = SHA256.Create())
        {
            string id = BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(archiveId)))
                                    .Replace("-", "").ToLowerInvariant();
            Save("{\"code\":\"OK\",\"archiveDigest\":\"" + id + "\",\"readOnly\":" +
                 (readOnly ? "true" : "false") + ",\"recordings\":" +
                 count.ToString(CultureInfo.InvariantCulture) + protection + "}");
        }
        Completed = true;
    }

    internal static void Error(string code)
    {
        if (failed) return;
        failed = true;
        string message;
        switch (code)
        {
            case "RUNTIME": message = "缺少浏览器运行组件，请使用完整的本地安装介质。"; break;
            case "CORE": message = "本地档案组件不可用，请检查安装文件。"; break;
            case "TIMEOUT": message = "本地服务响应超时，请关闭后重试。"; break;
            case "CHANNEL": message = "与本地档案的连接已中断，请重新打开羽迹。"; break;
            case "WEBVIEW": message = "无法启动本地界面，请检查 WebView2 运行环境。"; break;
            case "ARCHIVE": message = "档案无法安全打开。请保留原目录，检查权限和档案完整性。"; break;
            default: code = "RESOURCE"; message = "程序文件或本机目录未通过检查，请核对安装包和权限。"; break;
        }
        if (Hidden)
        {
            try { Save("{\"code\":\"" + code + "\"}"); }
            catch (Exception) { /* A failure to write the local diagnostic is never a successful start. */ }
        }
        else MessageBox.Show(message + "\n错误代码 " + code, "羽迹 RallyLens",
                             MessageBoxButtons.OK, MessageBoxIcon.Warning);
    }

    private static void Save(string contents)
    {
        if (ReportFile == null) throw new IOException();
        string scratch = ReportFile + "." + Guid.NewGuid().ToString("N") + ".tmp";
        using (var file = File.Open(scratch, FileMode.CreateNew, FileAccess.Write, FileShare.None))
        {
            byte[] bytes = Encoding.UTF8.GetBytes(contents);
            file.Write(bytes, 0, bytes.Length);
            file.Flush(true);
        }
        if (File.Exists(ReportFile)) File.Replace(scratch, ReportFile, null);
        else File.Move(scratch, ReportFile);
    }
}
