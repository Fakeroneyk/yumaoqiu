using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Security.Cryptography;
using System.Threading;

internal static class FrameChecks
{
    static int rejected;

    static void Check(bool ok, string label)
    {
        if (!ok) throw new InvalidOperationException(label);
    }

    static void Reject<T>(Action action) where T : Exception
    {
        try { action(); }
        catch (T) { rejected++; return; }
        throw new InvalidOperationException("missing rejection " + typeof(T).Name);
    }

    static string Hash(byte[] data)
    {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(data)).Replace("-", "").ToLowerInvariant();
    }

    static void Boundaries()
    {
        Size unit = new Size(1, 1);
        byte[] point = { 15, 49, 243 };
        string hash = Hash(point);
        foreach (int value in new[] { int.MinValue, -1, 0, 8193, int.MaxValue })
        {
            Reject<ArgumentException>(() => CameraFrameImage.Fit(value, 1, 0, unit));
            Reject<ArgumentException>(() => CameraFrameImage.Fit(1, value, 90, unit));
            Reject<ArgumentException>(() => CameraFrameImage.Fit(1, 1, 0, new Size(1, value)));
            Reject<ArgumentException>(() => CameraFrameImage.Fit(1, 1, 0, new Size(value, 1)));
        }
        foreach (int a in new[] { -90, 1, 45, 360, int.MaxValue })
            Reject<ArgumentException>(() => CameraFrameImage.Render(point, 1, 1, a, hash, unit, CancellationToken.None));
        Reject<ArgumentException>(() => CameraFrameImage.Fit(8192, 4321, 0, unit));
        Reject<ArgumentException>(() => CameraFrameImage.Fit(4321, 8192, 0, new Size(123, 122)));
        Reject<ArgumentException>(() => CameraFrameImage.Fit(1, 1, 0, new Size(8192, 8192)));
        Reject<ArgumentException>(() => CameraFrameImage.Fit(8192, 1, 90, unit));
        Reject<ArgumentException>(() => CameraFrameImage.Fit(1, 8192, 90, unit));
        foreach (byte[] data in new[] { null, new byte[2], new byte[4] })
            Reject<ArgumentException>(() => CameraFrameImage.Render(data, 1, 1, 0, hash, unit, CancellationToken.None));
        foreach (string wrong in new[] { null, "", hash.ToUpperInvariant(), hash + "\n", hash.Substring(1), new string('z', 64) })
            Reject<ArgumentException>(() => CameraFrameImage.Render(point, 1, 1, 0, wrong, unit, CancellationToken.None));
        Reject<InvalidDataException>(() => CameraFrameImage.Render(point, 1, 1, 0, new string('0', 64),
                                                                  unit, CancellationToken.None));
        point[1] ^= 1;
        Reject<InvalidDataException>(() => CameraFrameImage.Render(point, 1, 1, 0, hash, unit, CancellationToken.None));
        Reject<OperationCanceledException>(() => CameraFrameImage.Render(point, 1, 1, 0, Hash(point),
                                                                         unit, new CancellationToken(true)));
        Console.WriteLine("boundary rejections {0}", rejected);
    }

    // Exercise the same signed offset calculation as the locked bitmap, with
    // guard bytes and a length-checked managed array in place of Scan0.
    static void Strides()
    {
        int cases = 0, before = rejected;
        foreach (int width in new[] { 1, 2, 3, 4, 35, 64, 65, 8192 })
        foreach (int sign in new[] { 1, -1 })
        {
            int pitch = (3 * width + 3) & ~3;
            const int height = 5;
            int capacity = pitch * height;
            byte[] memory = new byte[capacity + 8];
            for (int y = 0; y < height; y++)
            {
                int start = CameraFrameImage.RowOffset(width, height, sign * pitch, y, capacity);
                for (int j = 0; j < 3 * width; j++) memory[4 + start + j] = (byte)(y + 1);
            }
            for (int y = 0; y < height; y++)
            for (int j = 0; j < pitch; j++)
            {
                int want = j >= 3 * width ? 0 : sign > 0 ? y + 1 : height - y;
                Check(memory[4 + y * pitch + j] == want, "pitch or padding");
            }
            for (int i = 0; i < 4; i++) Check(memory[i] == 0 && memory[4 + capacity + i] == 0, "guards");
            Reject<ArgumentException>(() => CameraFrameImage.RowOffset(width, height, sign * pitch, 0, capacity - 1));
            cases++;
        }
        foreach (int stride in new[] { 0, 4, -4, 7, 12, int.MaxValue, int.MinValue })
            Reject<ArgumentException>(() => CameraFrameImage.RowOffset(2, 2, stride, 0, 16));
        foreach (int row in new[] { -1, 2, int.MinValue, int.MaxValue })
            Reject<ArgumentException>(() => CameraFrameImage.RowOffset(2, 2, 8, row, 16));
        Console.WriteLine("signed layout {0} rejected {1}", cases, rejected - before);
    }

    static void Recordings()
    {
        int count = 0, pixels = 0;
        foreach (string line in File.ReadAllLines("images.txt"))
        {
            string[] fields = line.Split(' ');
            string id = fields[0];
            int w = int.Parse(fields[1]), h = int.Parse(fields[2]), a = int.Parse(fields[3]);
            Size view = a % 180 == 0 ? new Size(w, h) : new Size(h, w);
            byte[] original = File.ReadAllBytes(id + ".rgb");
            byte[] expected = File.ReadAllBytes(id + ".expected");
            using (var result = CameraFrameImage.Render(original, w, h, a, fields[4], view, CancellationToken.None))
            {
                Check(result.Size == view && expected.Length == original.Length, id);
                for (int y = 0; y < view.Height; y++)
                for (int x = 0; x < view.Width; x++)
                {
                    int k = (y * view.Width + x) * 3;
                    Color got = result.GetPixel(x, y);
                    Check(got.R == expected[k] && got.G == expected[k + 1] && got.B == expected[k + 2], id);
                    pixels++;
                }
            }
            Check(Hash(original) == fields[4], "source changed");
            count++;
        }
        Check(count == 16 && pixels == 36632, "coverage");
        Console.WriteLine("recordings {0} pixels {1}", count, pixels);
    }

    static void Large(int w, int h, int rotation, Size target)
    {
        byte[] rgb = new byte[w * h * 3];
        for (int i = 0; i < rgb.Length; i += 3)
        {
            rgb[i] = 255;
            rgb[i + 1] = 201;
            rgb[i + 2] = 128;
        }
        string hash = Hash(rgb);
        var elapsed = Stopwatch.StartNew();
        using (var result = CameraFrameImage.Render(rgb, w, h, rotation, hash, target, CancellationToken.None))
        {
            var c = result.GetPixel((target.Width - 1) / 2, (target.Height - 1) / 2);
            Check(c.R == 255 && c.G == 201 && c.B == 128, "area overflow");
        }
        elapsed.Stop();
        using (var proc = Process.GetCurrentProcess())
            Console.WriteLine("large {0}x{1} rotation {2} into {3}x{4} bytes {5} ms {6} peak_working_set {7}",
                              w, h, rotation, target.Width, target.Height, rgb.Length, elapsed.ElapsedMilliseconds,
                              proc.PeakWorkingSet64);
        Check(hash == Hash(rgb), "large source changed");
    }

    static void CancelAndRetry()
    {
        const int width = 3840, height = 2160;
        byte[] rgb = new byte[width * height * 3];
        string hash = Hash(rgb);
        using (var source = new CancellationTokenSource())
        using (var start = new ManualResetEventSlim())
        {
            var worker = new Thread(() => { start.Wait(); Thread.Sleep(10); source.Cancel(); });
            worker.Start();
            try
            {
                start.Set();
                Reject<OperationCanceledException>(() =>
                {
                    using (CameraFrameImage.Render(rgb, width, height, 270, hash,
                                                  new Size(1920, 1920), source.Token)) {}
                });
            }
            finally { worker.Join(); }
        }
        using (var good = CameraFrameImage.Render(rgb, width, height, 270, hash,
                                                  new Size(54, 96), CancellationToken.None))
            Check(good.GetPixel(0, 0).ToArgb() == Color.Black.ToArgb(), "retry");
        Console.WriteLine("cancel and retry OK");
    }

    static int Main(string[] args)
    {
        try
        {
            if (args[0] == "small")
            {
                Boundaries();
                Strides();
                PixelChecks.Run();
                Recordings();
            }
            else if (args[0] == "large")
            {
                CancelAndRetry();
                Large(3840, 2160, 90, new Size(1080, 1920));
                Large(8192, 4320, 180, new Size(8192, 4320));
                Large(8192, 4320, 0, new Size(2, 1));
            }
            else throw new ArgumentException();
            Console.WriteLine("PASS " + args[0]);
            return 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine(error);
            return 1;
        }
    }
}
