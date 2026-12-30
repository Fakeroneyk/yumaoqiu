using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Threading;

// One offscreen frame. Its owner must still check the selection and visibility
// at presentation time. Creating a bitmap does not authorize an observation.
internal static class CameraFrameImage
{
    const PixelFormat Format = PixelFormat.Format24bppRgb;

    static void ValidateSize(int width, int height)
    {
        if (width <= 0 || width > 8192 || height <= 0 || height > 8192 ||
            width * height > 8192 * 4320)
            throw new ArgumentOutOfRangeException();
    }

    // Position and increments in the original RGB24 array when walking the
    // displayed picture from its upper left. A registered 90 is counterclockwise.
    struct Layout
    {
        internal readonly int Width, Height, Start, Right, Down;

        internal Layout(int w, int h, int rotation)
        {
            ValidateSize(w, h);
            switch (rotation)
            {
                case 0:   Start = 0; Right = 3; Down = 3 * w; break;
                case 90:  Start = 3 * (w - 1); Right = 3 * w; Down = -3; break;
                case 180: Start = 3 * (w * h - 1); Right = -3; Down = -3 * w; break;
                case 270: Start = 3 * w * (h - 1); Right = -3 * w; Down = 3; break;
                default: throw new ArgumentOutOfRangeException("rotation");
            }
            Width = rotation % 180 == 0 ? w : h;
            Height = rotation % 180 == 0 ? h : w;
        }

        internal Rectangle Fit(Size view)
        {
            ValidateSize(view.Width, view.Height);
            int w = Math.Min(Width, view.Width), h = Math.Min(Height, view.Height);
            if (w * Height > h * Width) w = h * Width / Height;
            else h = w * Height / Width;
            if (w == 0 || h == 0) throw new ArgumentOutOfRangeException("view");
            return new Rectangle((view.Width - w) / 2, (view.Height - h) / 2, w, h);
        }
    }

    internal static Rectangle Fit(int width, int height, int rotation, Size viewport)
    {
        return new Layout(width, height, rotation).Fit(viewport);
    }

    // Offset from the low end of a tightly DWORD-aligned 24bpp allocation.
    internal static int RowOffset(int width, int height, int stride, int row, int capacity)
    {
        ValidateSize(width, height);
        int pitch = (3 * width + 3) & ~3;
        if ((stride != pitch && stride != -pitch) || capacity < pitch * height || row < 0 || row >= height)
            throw new ArgumentException();
        return (stride > 0 ? row : height - 1 - row) * pitch;
    }

    static byte[] VerifiedCopy(byte[] rgb, int length, string digest, CancellationToken cancel)
    {
        if (rgb == null || rgb.Length != length || digest == null || digest.Length != 64)
            throw new ArgumentException();
        foreach (char c in digest)
            if (!(c >= '0' && c <= '9') && !(c >= 'a' && c <= 'f'))
                throw new ArgumentException("digest");

        // The caller's array can change concurrently. Hash exactly the bytes
        // that the pixel loop will read, never a second view of the input.
        byte[] copy = new byte[length];
        using (var hash = SHA256.Create())
        {
            for (int offset = 0; offset < length;)
            {
                cancel.ThrowIfCancellationRequested();
                int count = Math.Min(256 * 1024, length - offset);
                Buffer.BlockCopy(rgb, offset, copy, offset, count);
                hash.TransformBlock(copy, offset, count, copy, offset);
                offset += count;
            }
            hash.TransformFinalBlock(new byte[0], 0, 0);
            if (BitConverter.ToString(hash.Hash).Replace("-", "").ToLowerInvariant() != digest)
                throw new InvalidDataException();
        }
        return copy;
    }

    static void NativeRow(Layout src, byte[] pixels, byte[] row, int left, int y)
    {
        int k = src.Start + y * src.Down;
        for (int x = 0, i = left * 3; x < src.Width; x++, i += 3, k += src.Right)
        {
            row[i] = pixels[k + 2];
            row[i + 1] = pixels[k + 1];
            row[i + 2] = pixels[k];
        }
    }

    // Work in units of 1/box.Width and 1/box.Height of a source pixel.
    // Each destination pixel covers exactly src.Width * src.Height such cells.
    // A channel sum may exceed 32 bits even though every array index fits.
    static void ScaledRow(Layout src, byte[] pixels, byte[] row, Rectangle box, int y, CancellationToken cancel)
    {
        int top = y * src.Height, bottom = top + src.Height;
        int first = top / box.Height, last = (bottom - 1) / box.Height;
        int area = src.Width * src.Height;
        for (int x = 0, i = box.Left * 3; x < box.Width; x++, i += 3)
        {
            int left = x * src.Width, right = left + src.Width;
            int from = left / box.Width, to = (right - 1) / box.Width;
            long r = area / 2, g = r, b = r;
            for (int v = first; v <= last; v++)
            {
                if (x == 0 || (v - first) % 64 == 0) cancel.ThrowIfCancellationRequested();
                int dy = Math.Min(bottom, (v + 1) * box.Height) - Math.Max(top, v * box.Height);
                int k = src.Start + v * src.Down + from * src.Right;
                for (int u = from; u <= to; u++, k += src.Right)
                {
                    int dx = Math.Min(right, (u + 1) * box.Width) - Math.Max(left, u * box.Width);
                    long weight = (long)dx * dy;
                    r += pixels[k] * weight;
                    g += pixels[k + 1] * weight;
                    b += pixels[k + 2] * weight;
                }
            }
            row[i] = (byte)(b / area);
            row[i + 1] = (byte)(g / area);
            row[i + 2] = (byte)(r / area);
        }
    }

    static void Fill(Bitmap image, Rectangle box, Layout src, byte[] pixels, CancellationToken cancel)
    {
        int w = image.Width, h = image.Height;
        var row = new byte[3 * w];
        int capacity = ((row.Length + 3) & ~3) * h;
        var data = image.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.WriteOnly, Format);
        try
        {
            if (data.Scan0 == IntPtr.Zero || data.PixelFormat != Format || data.Width != w || data.Height != h)
                throw new InvalidDataException();
            int top = RowOffset(w, h, data.Stride, 0, capacity);
            for (int y = 0; y < h; y++)
            {
                cancel.ThrowIfCancellationRequested();
                if (y >= box.Top && y < box.Bottom)
                {
                    if (src.Width == box.Width && src.Height == box.Height)
                        NativeRow(src, pixels, row, box.Left, y - box.Top);
                    else ScaledRow(src, pixels, row, box, y - box.Top, cancel);
                }
                else if (y == box.Bottom) Array.Clear(row, 0, row.Length);

                int delta = RowOffset(w, h, data.Stride, y, capacity) - top;
                Marshal.Copy(row, 0, IntPtr.Add(data.Scan0, delta), row.Length);
            }
        }
        finally { image.UnlockBits(data); }
    }

    // Ownership of the completed bitmap passes to the caller only on success.
    internal static Bitmap Render(byte[] rgb, int width, int height, int rotation,
                                  string sha256, Size viewport, CancellationToken cancel)
    {
        cancel.ThrowIfCancellationRequested();
        var layout = new Layout(width, height, rotation);
        Rectangle box = layout.Fit(viewport);
        byte[] pixels = VerifiedCopy(rgb, 3 * width * height, sha256, cancel);
        cancel.ThrowIfCancellationRequested();
        var image = new Bitmap(viewport.Width, viewport.Height, Format);
        try
        {
            Fill(image, box, layout, pixels, cancel);
            cancel.ThrowIfCancellationRequested();
            return image;
        }
        catch
        {
            image.Dispose();
            throw;
        }
    }
}
