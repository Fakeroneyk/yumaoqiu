// Offline Lite fallback. Only the native host receives absolute paths.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using Microsoft.Win32.SafeHandles;

internal static class LitePreview
{
    static readonly CultureInfo Invariant = CultureInfo.InvariantCulture;
    const string Bin = @"out\app\ddadca0cf491\core\media";
    const string Encoder = "0458a1c186b23ba7adc9bcfca30d9e681f1ea6d81bd9f7ea957dd7bc9b0e3a0c";
    const string Probe = "758afd32f3c739f1e3d8befaf3af5bc26d375631504d56d8d230e17e9ac2b0fb";

    static void Require(bool ok)
    {
        if (!ok) throw new InvalidDataException();
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern uint QueryDosDevice(string drive, StringBuilder value, int length);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern SafeFileHandle CreateFile(string path, uint access, FileShare share, IntPtr security,
                                            uint creation, uint flags, IntPtr template);

    // Pin every parent without delete sharing to avoid reopening via a renamed directory.
    sealed class Access : IDisposable
    {
        readonly Stack<IDisposable> leases = new Stack<IDisposable>();

        internal void DirectoryPath(string path, bool create)
        {
            Require(Regex.IsMatch(path, @"\A[A-Za-z]:\\") && path.Substring(2).IndexOfAny(
                Path.GetInvalidPathChars()) < 0 && path.IndexOfAny(new[] { ':', '/', '*', '?' }, 2) < 0);
            var device = new StringBuilder(1024);
            Require(QueryDosDevice(path.Substring(0, 2), device, device.Capacity) > 0 &&
                Regex.IsMatch(device.ToString(), @"\A\\Device\\HarddiskVolume[0-9]+\z", RegexOptions.IgnoreCase));
            string parent = path.Substring(0, 3);
            Require(new DriveInfo(parent).DriveType == DriveType.Fixed && Path.GetFullPath(path) == path);
            if (path == parent) return;
            foreach (string part in path.Substring(3).Split('\\'))
            {
                Require(part.Length > 0 && part.TrimEnd(' ', '.') == part);
                parent = Path.Combine(parent, part);
                if (create && !Directory.Exists(parent)) Directory.CreateDirectory(parent);
                var h = CreateFile(parent, 0x20, FileShare.ReadWrite, IntPtr.Zero, 3, 0x02300000, IntPtr.Zero);
                leases.Push(h);
                Require(!h.IsInvalid && ((int)File.GetAttributes(parent) & 0x441410) == 16);
            }
        }

        internal FileStream Open(string file)
        {
            Require(!String.IsNullOrEmpty(file) && Regex.IsMatch(file, @"\A[A-Za-z]:\\") &&
                    file.IndexOfAny(new[] { '/', ':', '*', '?' }, 2) < 0 && Path.GetFullPath(file) == file);
            DirectoryPath(Path.GetDirectoryName(file), false);
            Require(!Regex.IsMatch(Path.GetFileName(file), @"^(CON|PRN|AUX|NUL|COM\d|LPT\d)(\.|$)",
                                   RegexOptions.IgnoreCase | RegexOptions.CultureInvariant));
            Require(((int)File.GetAttributes(file) & 0x441410) == 0);
            var handle = CreateFile(file, 0x80000000, FileShare.Read, IntPtr.Zero, 3, 0x00300000, IntPtr.Zero);
            leases.Push(handle);
            Require(!handle.IsInvalid && ((int)File.GetAttributes(file) & 0x441410) == 0);
            var stream = new FileStream(handle, FileAccess.Read);
            leases.Push(stream);
            Require(stream.Length > 0);
            return stream;
        }

        internal string Tool(string root, string name, string expected, CancellationToken stop)
        {
            string path = Path.Combine(root, Bin, name + ".exe");
            Require(Digest(Open(path), stop, null) == expected);
            return path;
        }

        public void Dispose()
        {
            while (leases.Count > 0) leases.Pop().Dispose();
        }
    }

    static string Hex(byte[] bytes)
    {
        return BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant();
    }

    static string BoundName(string sourceHash, string previewHash)
    {
        using (var sha = SHA256.Create())
            return Hex(sha.ComputeHash(Encoding.ASCII.GetBytes(sourceHash + previewHash)));
    }

    static string Digest(FileStream f, CancellationToken stop, Action<int> report)
    {
        using (var sha = SHA256.Create())
        {
            f.Position = 0;
            byte[] buffer = new byte[1024 * 1024];
            int last = 0;
            while (f.Position < f.Length)
            {
                stop.ThrowIfCancellationRequested();
                int n = f.Read(buffer, 0, buffer.Length);
                Require(n > 0);
                sha.TransformBlock(buffer, 0, n, null, 0);
                int done = (int)(19.0 * f.Position / f.Length);
                if (done > last && report != null) report(done);
                last = done;
            }
            sha.TransformFinalBlock(buffer, 0, 0);
            return Hex(sha.Hash);
        }
    }

    static void CheckKey(FileStream source, string key)
    {
        Require(key != null && Regex.IsMatch(key, @"\A[0-9a-f]{40}\z"));
        using (var sha = SHA256.Create())
        {
            byte[] prefix = Encoding.ASCII.GetBytes(source.Length.ToString(Invariant) + "/");
            sha.TransformBlock(prefix, 0, prefix.Length, null, 0);
            int count = (int)Math.Min(131072L, source.Length);
            using (var reader = new BinaryReader(source, Encoding.UTF8, true))
            {
                for (int i = 0; i <= 4; i++)
                {
                    source.Position = (source.Length - count) * i / 4;
                    byte[] data = reader.ReadBytes(count);
                    Require(data.Length == count);
                    sha.TransformBlock(data, 0, count, null, 0);
                }
            }
            sha.TransformFinalBlock(prefix, 0, 0);
            Require(Hex(sha.Hash).Substring(0, 40) == key);
        }
    }

    static string Input(string path, bool partial)
    {
        var ext = Path.GetExtension(path).ToLowerInvariant();
        bool mov = partial || ext == ".mov" || ext == ".mp4" || ext == ".m4v";
        Require(mov || ext == ".mkv" || ext == ".webm");
        return " -protocol_whitelist file -f " + (mov ? "mov -enable_drefs 0" : "matroska");
    }

    static void Kill(Process process)
    {
        try { if (!process.HasExited) process.Kill(); }
        catch (InvalidOperationException) {}
        catch (System.ComponentModel.Win32Exception) {}
    }

    static void Run(string tool, string args, CancellationToken stop, Action<string> line)
    {
        stop.ThrowIfCancellationRequested();
        var info = new ProcessStartInfo(tool, "-v quiet " + args) {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true,
            WorkingDirectory = Path.GetDirectoryName(tool)
        };
        info.EnvironmentVariables.Remove("FFREPORT");
        using (var p = Process.Start(info))
        using (stop.Register(() => Kill(p)))
        {
            try
            {
                string value;
                while ((value = p.StandardOutput.ReadLine()) != null)
                {
                    stop.ThrowIfCancellationRequested();
                    line(value);
                }
                p.WaitForExit();
                stop.ThrowIfCancellationRequested();
                Require(p.ExitCode == 0);
            }
            finally
            {
                Kill(p);
                p.WaitForExit();
            }
        }
    }

    sealed class Track
    {
        internal decimal Start;
        internal int Duration;
    }

    static Track ReadTrack(string probe, string file, bool preview, CancellationToken stop)
    {
        var fields = new Dictionary<string, string>();
        Run(probe, Input(file, preview) + " -select_streams V:0 -show_entries " +
            "stream=codec_name,width,height,start_pts,duration_ts,time_base -of default=noprint_wrappers=1 \"" +
            file + "\"", stop, line => {
                int split = line.IndexOf('=');
                if (split > 0) fields[line.Substring(0, split)] = line.Substring(split + 1);
            });
        Require(fields.ContainsKey("time_base") && fields.ContainsKey("duration_ts"));
        var time = fields["time_base"].Split('/');
        decimal scale = Decimal.Parse(time[0], Invariant) / Decimal.Parse(time[1], Invariant);
        int width = Int32.Parse(fields["width"], Invariant), height = Int32.Parse(fields["height"], Invariant);
        Require(width > 0 && height > 0 && scale > 0);
        if (preview) Require(fields["codec_name"] == "h264" && width <= 1280 && height <= 720);
        long ticks, start;
        Int64.TryParse(fields["start_pts"], NumberStyles.Integer, Invariant, out start);
        Int64.TryParse(fields["duration_ts"], NumberStyles.Integer, Invariant, out ticks);
        var track = new Track {
            Start = start * scale,
            Duration = (int)(ticks * 1000m * Decimal.Parse(time[0], Invariant) / Decimal.Parse(time[1], Invariant))
        };
        if (preview) Require(track.Duration > 0 && Math.Abs(track.Start) < 0.002m);
        return track;
    }

    internal static int VideoMilliseconds(string root, string path, CancellationToken stop)
    {
        return VideoMilliseconds(root, path, null, stop);
    }

    internal static int VideoMilliseconds(string root, string path, string key, CancellationToken stop)
    {
        var info = Inspect(root, path, key, stop);
        Require(info.Item1 > 0);
        return info.Item1;
    }

    // Only zero-based streams with a known visual end may keep the direct timeline.
    internal static Tuple<int, bool> Inspect(string root, string path, string key, CancellationToken stop)
    {
        stop.ThrowIfCancellationRequested();
        using (var access = new Access())
        {
            FileStream f = access.Open(path);
            if (key != null) CheckKey(f, key);
            string probe = access.Tool(root, "ffprobe", Probe, stop);
            var track = ReadTrack(probe, path, false, stop);
            return Tuple.Create(track.Duration, track.Start != 0);
        }
    }

    internal static string Convert(string root, string source, string key, CancellationToken stop, Action<int> progress)
    {
        stop.ThrowIfCancellationRequested();
        using (var access = new Access())
        {
            string input = Input(source, false);
            var original = access.Open(source);
            CheckKey(original, key);
            string probe = access.Tool(root, "ffprobe", Probe, stop);
            Track track = ReadTrack(probe, source, false, stop);
            string sourceHash = Digest(original, stop, progress);
            string folder = Path.Combine(root, ".local", "lite-preview", "v2-" + sourceHash);
            access.DirectoryPath(folder, true);

            foreach (string entry in Directory.EnumerateFiles(folder, "*.mp4"))
            {
                string hash = Path.GetFileNameWithoutExtension(entry);
                if (!Regex.IsMatch(hash, @"\A[0-9a-f]{64}\z")) continue;
                using (var check = new Access())
                {
                    Require(BoundName(sourceHash, Digest(check.Open(entry), stop, null)) == hash);
                    var cached = ReadTrack(probe, entry, true, stop);
                    if (track.Duration > 0) Require(Math.Abs(cached.Duration - track.Duration) <= 1);
                    stop.ThrowIfCancellationRequested();
                    if (progress != null) progress(100);
                    return entry;
                }
            }

            string encoder = access.Tool(root, "ffmpeg", Encoder, stop);
            string temp = Path.Combine(folder, Guid.NewGuid().ToString("N") + ".partial");
            string args = "-nostdin -xerror -n -stats_period 0.1 -progress pipe:1 -nostats -copyts" + input +
                " -itsoffset " + (-track.Start).ToString("0.#########", Invariant) + " -i \"" + source + "\"" +
                " -map 0:V:0 -map 0:a:0? -map_metadata -1 -map_chapters -1" +
                @" -vf scale=min(1280\,iw):min(720\,ih):force_original_aspect_ratio=decrease:force_divisible_by=2" +
                " -fps_mode passthrough -enc_time_base:v demux -c:v libx264 -pix_fmt yuv420p" +
                " -threads 4 -preset veryfast -crf 23 -af atrim=start=0 -c:a aac -ac 2 -b:a 128k" +
                " -abort_on empty_output_stream -f mp4 \"" + temp + "\"";
            int last = 20;
            if (progress != null) progress(last);
            Run(encoder, args, stop, line => {
                long us;
                // With -copyts a short run can report only one sample, at out_time_us=0.
                if (progress != null && last == 20 && line.StartsWith("frame=", StringComparison.Ordinal) &&
                    Int64.TryParse(line.Substring(6), out us) && us > 0) progress(last = 21);
                if (progress == null || track.Duration <= 0 || !line.StartsWith("out_time_us=", StringComparison.Ordinal)
                    || !Int64.TryParse(line.Substring(12), out us) || us < 0) return;
                int value = (int)Math.Min(95, 20 + 75.0 * us / (1000.0 * track.Duration));
                if (value > last) progress(last = value);
            });
            string output;
            using (var check = new Access())
            {
                string hash = Digest(check.Open(temp), stop, null);
                var rendered = ReadTrack(probe, temp, true, stop);
                if (track.Duration > 0) Require(Math.Abs(rendered.Duration - track.Duration) <= 1);
                output = Path.Combine(folder, BoundName(sourceHash, hash) + ".mp4");
            }
            stop.ThrowIfCancellationRequested();
            File.Move(temp, output);
            if (progress != null) progress(100);
            return output;
        }
    }
}
