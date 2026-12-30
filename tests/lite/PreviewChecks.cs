// TEST-257. Run only against generated fixtures in .local/257-preview.
using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Security.Cryptography;
using System.Text;

internal static class PreviewChecks
{
    static void Check(bool ok)
    {
        if (!ok) throw new InvalidDataException("check");
    }

    static void Reject(Action test)
    {
        try { test(); }
        catch (InvalidDataException) { return; }
        catch (IOException) { return; }
        throw new Exception("unexpected acceptance");
    }

    static string Sample(string path)
    {
        byte[] data = File.ReadAllBytes(path);
        const int block = 131072;
        using (var sha = SHA256.Create())
        using (var target = new MemoryStream())
        {
            var prefix = Encoding.ASCII.GetBytes(data.LongLength.ToString(System.Globalization.CultureInfo.InvariantCulture) + "/");
            target.Write(prefix, 0, prefix.Length);
            for (int i = 0; i <= 4; i++)
                target.Write(data, Math.Max(data.Length - block, 0) * i / 4, Math.Min(data.Length, block));
            return BitConverter.ToString(sha.ComputeHash(target.ToArray()), 0, 20).Replace("-", "").ToLowerInvariant();
        }
    }

    static string Fixture(string lab, string name, string args)
    {
        string path = Path.Combine(lab, name);
        var ffmpeg = Path.GetFullPath(@"out\app\ddadca0cf491\core\media\ffmpeg.exe");
        var info = new ProcessStartInfo(ffmpeg, "-v error -nostdin -n -f lavfi " + args + " \"" + path + "\"")
            { UseShellExecute = false, CreateNoWindow = true };
        using (var p = Process.Start(info))
        {
            p.WaitForExit();
            Check(p.ExitCode == 0);
        }
        return path;
    }

    static void Main()
    {
        string root = Directory.GetCurrentDirectory();
        string lab = Path.Combine(root, @".local\257-preview", Guid.NewGuid().ToString("N").Substring(0, 10));
        Directory.CreateDirectory(lab);
        Console.WriteLine("batch " + Path.GetFileName(lab));
        string source = Fixture(lab, "测试 & [a] %% 01.mp4",
            "-i testsrc2=size=1440x810:rate=30000/1001:duration=2 -f lavfi -i sine=duration=2.5 " +
            "-map 0:v -map 1:a -c:v libx265 -tag:v hvc1 -pix_fmt yuv420p10le -preset ultrafast " +
            "-x265-params log-level=error:pools=2 -c:a aac -output_ts_offset 4");
        string silent = Fixture(lab, "silent.webm",
            "-i testsrc=size=143x87:duration=1:rate=15 -pix_fmt yuv444p -c:v libvpx-vp9 -cpu-used 7");
        var token = CancellationToken.None;
        string key = Sample(source);
        Check(LitePreview.VideoMilliseconds(root, source, key, token) == 2002);
        Reject(() => LitePreview.VideoMilliseconds(root, source, key + "x", token));
        Reject(() => LitePreview.Convert(root, source, new string('0', 40), token, null));
        Reject(() => LitePreview.Convert(root, source + ":ads.mp4", key, token, null));
        Reject(() => LitePreview.Convert(root, @"\\invalid\test\movie.mp4", key, token, null));
        Reject(() => LitePreview.Convert(root, Path.Combine(lab, @".\silent.webm"), Sample(silent), token, null));
        Console.WriteLine("key, duration without audio padding, wrong key, streams, remote, traversal OK");
        using (var cts = new CancellationTokenSource())
        {
            cts.Cancel();
            try { LitePreview.Convert(root, source, key, cts.Token, null); throw new Exception("cancel"); }
            catch (OperationCanceledException) {}
        }
        int stage = -1;
        string first = LitePreview.Convert(root, source, key, token, n => { Check(n >= stage); stage = n; });
        Check(stage == 100 && File.Exists(first) && first != source && Sample(source) == key);
        Check(LitePreview.VideoMilliseconds(root, first, token) == 2002);
        Check(LitePreview.Convert(root, source, key, token, null) == first);
        string second = LitePreview.Convert(root, silent, Sample(silent), token, null);
        Check(second != first && LitePreview.VideoMilliseconds(root, second, token) > 900);
        Console.WriteLine("cancel, progress, HEVC, offset, cache reuse, silent WebM OK");
        Console.WriteLine(Path.GetFileName(first) + " " + Path.GetFileName(second));

        // A fresh source goes through the real encoder, even after a previous run.
        string cancel = Fixture(lab, "cancel.mp4",
            "-i testsrc2=size=1280x720:rate=30:duration=3 -c:v libx264 -preset ultrafast -threads 2 " +
            "-metadata title=" + Path.GetFileName(lab));
        using (var cts = new CancellationTokenSource())
        {
            try
            {
                LitePreview.Convert(root, cancel, Sample(cancel), cts.Token,
                    n => { if (n > 20 && n < 100) cts.Cancel(); });
                throw new Exception("in-flight cancel");
            }
            catch (OperationCanceledException) { Check(cts.IsCancellationRequested); }
        }
        using (var f = File.Open(cancel, FileMode.Open, FileAccess.Read, FileShare.None)) Check(f.Length > 0);
        Console.WriteLine("active cancel and release OK");
    }
}
