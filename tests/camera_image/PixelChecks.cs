using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.Security.Cryptography;
using System.Threading;

internal static class PixelChecks
{
    static string Digest(byte[] rgb)
    {
        using (var hash = SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(rgb)).Replace("-", "").ToLowerInvariant();
    }

    static void Compare(byte[] rgb, int width, int height, int rotation, Size view,
                        Rectangle box, Color[,] expected, ref int cases, ref int pixels)
    {
        string label = width + "x" + height + "/" + rotation + " in " + view;
        if (CameraFrameImage.Fit(width, height, rotation, view) != box)
            throw new Exception("Fit " + label);
        byte[] before = (byte[])rgb.Clone();
        using (var bitmap = CameraFrameImage.Render(rgb, width, height, rotation,
                                                   Digest(before), view, CancellationToken.None))
        {
            if (bitmap.Size != view || bitmap.PixelFormat != PixelFormat.Format24bppRgb)
                throw new Exception("Bitmap " + label);
            for (int y = 0; y < view.Height; y++)
            for (int x = 0; x < view.Width; x++)
            {
                Color want = box.Contains(x, y) ? expected[y - box.Top, x - box.Left] : Color.Black;
                Color got = bitmap.GetPixel(x, y);
                if (got.ToArgb() != want.ToArgb())
                    throw new Exception(label + " (" + x + "," + y + ") expected " + want + " got " + got);
                pixels++;
            }
        }
        for (int i = 0; i < before.Length; i++)
            if (rgb[i] != before[i]) throw new Exception("Input changed " + label);
        cases++;
    }

    // Subdivide a destination pixel into sourceWidth x sourceHeight equal cells.
    // Count samples on this exact lattice independently of the renderer's weights.
    static Color[,] Shrink(Color[,] source, Size size)
    {
        int h = source.GetLength(0), w = source.GetLength(1), area = w * h;
        if (w == size.Width && h == size.Height) return source;
        var result = new Color[size.Height, size.Width];
        for (int y = 0; y < size.Height; y++)
        for (int x = 0; x < size.Width; x++)
        {
            int r = 0, g = 0, b = 0;
            for (int v = 0; v < h; v++)
            for (int u = 0; u < w; u++)
            {
                Color p = source[(y * h + v) / size.Height, (x * w + u) / size.Width];
                r += p.R;
                g += p.G;
                b += p.B;
            }
            result[y, x] = Color.FromArgb((r + area / 2) / area, (g + area / 2) / area,
                                          (b + area / 2) / area);
        }
        return result;
    }

    static void Pattern(int w, int h, Size view, Rectangle box, ref int cases, ref int pixels)
    {
        var rgb = new byte[3 * w * h];
        var source = new Color[h, w];
        for (int y = 0; y < h; y++)
        for (int x = 0; x < w; x++)
        {
            int k = 3 * (y * w + x);
            rgb[k] = (byte)((7 + x * 71 + y * 31) % 256);
            rgb[k + 1] = (byte)((159 + x * 17 + y * 67) % 256);
            rgb[k + 2] = (byte)((43 + x * 127 + y * 23) % 256);
            source[y, x] = Color.FromArgb(rgb[k], rgb[k + 1], rgb[k + 2]);
        }
        for (int angle = 0; angle < 360; angle += 90)
        {
            Compare(rgb, w, h, angle, view, box, Shrink(source, box.Size), ref cases, ref pixels);
            int rows = source.GetLength(0), cols = source.GetLength(1);
            var turned = new Color[cols, rows];
            for (int y = 0; y < rows; y++)
            for (int x = 0; x < cols; x++)
                turned[cols - 1 - x, y] = source[y, x];
            source = turned;
            view = new Size(view.Height, view.Width);
            box = new Rectangle(box.Top, box.Left, box.Height, box.Width);
        }
    }

    internal static void Run()
    {
        int cases = 0, pixels = 0;
        // Six independent color labels, including all four corners. Repeat the
        // first request after the other rotations with exactly the same bytes.
        byte[] rgb = { 255,0,0, 0,255,0, 0,0,255, 0,255,255, 255,0,255, 255,255,0 };
        Color a = Color.Red, b = Color.Lime, c = Color.Blue;
        Color d = Color.Cyan, e = Color.Magenta, f = Color.Yellow;
        Rectangle wide = new Rectangle(0, 0, 3, 2), tall = new Rectangle(0, 0, 2, 3);
        var original = new Color[,] { { a,b,c }, { d,e,f } };
        Compare(rgb, 3, 2, 0, wide.Size, wide, original, ref cases, ref pixels);
        Compare(rgb, 3, 2, 90, tall.Size, tall, new Color[,] { { c,f }, { b,e }, { a,d } }, ref cases, ref pixels);
        Compare(rgb, 3, 2, 180, wide.Size, wide, new Color[,] { { f,e,d }, { c,b,a } }, ref cases, ref pixels);
        Compare(rgb, 3, 2, 270, tall.Size, tall, new Color[,] { { d,a }, { e,b }, { f,c } }, ref cases, ref pixels);
        Compare(rgb, 3, 2, 0, wide.Size, wide, original, ref cases, ref pixels);

        // Mean RGB = (0.5, 2.25, 254.75). Distinguishes half-up from ties-to-even.
        Compare(new byte[] { 0,2,254, 1,2,255, 0,2,255, 1,3,255 }, 2, 2, 0,
                new Size(1, 1), new Rectangle(0, 0, 1, 1),
                new Color[,] { { Color.FromArgb(1, 2, 255) } }, ref cases, ref pixels);

        Pattern(1, 1, new Size(4, 3), new Rectangle(1, 1, 1, 1), ref cases, ref pixels);
        Pattern(1, 7, new Size(4, 10), new Rectangle(1, 1, 1, 7), ref cases, ref pixels);
        Pattern(8, 1, new Size(13, 4), new Rectangle(2, 1, 8, 1), ref cases, ref pixels);
        Pattern(3, 5, new Size(1, 7), new Rectangle(0, 3, 1, 1), ref cases, ref pixels);
        Pattern(5, 3, new Size(7, 1), new Rectangle(3, 0, 1, 1), ref cases, ref pixels);
        Pattern(7, 5, new Size(4, 8), new Rectangle(0, 3, 4, 2), ref cases, ref pixels);
        Pattern(7, 5, new Size(8, 3), new Rectangle(2, 0, 4, 3), ref cases, ref pixels);
        Pattern(7, 5, new Size(6, 5), new Rectangle(0, 0, 6, 4), ref cases, ref pixels);
        Pattern(8, 6, new Size(6, 9), new Rectangle(0, 2, 6, 4), ref cases, ref pixels);
        Pattern(65, 35, new Size(71, 42), new Rectangle(3, 3, 65, 35), ref cases, ref pixels);
        Pattern(65, 35, new Size(32, 22), new Rectangle(0, 2, 32, 17), ref cases, ref pixels);
        Console.WriteLine("pixel cases {0} compared {1}", cases, pixels);
    }
}
