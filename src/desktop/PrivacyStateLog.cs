using Microsoft.Win32.SafeHandles;
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

// A choice is history only. Neither this file nor a previous process can opt
// a new writer out of protection. Never truncate, repair or replace a record.
internal sealed class PrivacyStateLog
{
    const int Prefix = 4 + 32, HashSize = 32, Record = Prefix + 1 + HashSize + HashSize;
    const int Limit = 4 * 1024 * 1024;
    readonly string work, folder, path, identity;
    readonly byte[] header;
    internal readonly string Key;

    internal string DiskKey { get { return @"Global\" + Key + ".disk"; } }

    internal PrivacyStateLog(string work, string archive)
    {
        if (archive == null || !Regex.IsMatch(archive, @"\A[0-9a-f]{32}\z") ||
            work == null || !Regex.IsMatch(work, @"\A[A-Za-z]:\\[^:]") ||
            !String.Equals(Path.GetFullPath(work), work, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException();
        this.work = work;
        folder = Path.Combine(work, "privacy");
        path = Path.Combine(folder, archive + ".rlp");
        header = Encoding.ASCII.GetBytes("RLP1" + archive);
        using (Pins pins = new Pins())
            identity = pins.Work(work);
        Key = "RallyLens.Privacy.1." + identity + "." + archive;
    }

    // Do not follow paths between validating a directory and using it.
    sealed class Pins : IDisposable
    {
        readonly Stack<SafeFileHandle> held = new Stack<SafeFileHandle>();

        internal string Work(string directory)
        {
            DriveInfo drive = new DriveInfo(directory.Substring(0, 3));
            if (drive.DriveType != DriveType.Fixed || drive.DriveFormat != "NTFS")
                throw new InvalidDataException();
            string root = directory.Substring(0, 3);
            FileInfoNative info = new FileInfoNative();
            foreach (string part in directory.Substring(3).Split('\\'))
            {
                if (part.Length == 0 || part.EndsWith(".") || part.EndsWith(" "))
                    throw new InvalidDataException();
                root = Path.Combine(root, part);
                info = Pin(root);
            }
            return info.Volume.ToString("X8") + info.High.ToString("X8") + info.Low.ToString("X8");
        }

        internal FileInfoNative Pin(string directory)
        {
            FileInfoNative info;
            held.Push(Acquire(directory, true, false, false, out info));
            return info;
        }

        // An existing zero-length marker rules out treating a missing log
        // as first use. Pin it over the full read/append operation.
        internal void Marker(string path, bool create)
        {
            FileInfoNative info;
            held.Push(Acquire(path, false, create, create, out info));
            if (info.SizeHigh != 0 || info.SizeLow != 0) throw new InvalidDataException();
        }

        public void Dispose()
        {
            while (held.Count != 0) held.Pop().Dispose();
        }
    }

    [StructLayout(LayoutKind.Sequential)]
    struct FileInfoNative
    {
        internal uint Flags;
        internal System.Runtime.InteropServices.ComTypes.FILETIME Created, Accessed, Modified;
        internal uint Volume, SizeHigh, SizeLow, Links, High, Low;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern SafeFileHandle CreateFileW(string name, uint access, FileShare share,
        IntPtr security, FileMode mode, uint flags, IntPtr template);

    [DllImport("kernel32.dll")]
    static extern bool GetFileInformationByHandle(SafeFileHandle file, out FileInfoNative info);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CreateDirectoryW(string name, IntPtr security);

    static SafeFileHandle Acquire(string name, bool directory, bool write, bool create,
                                  out FileInfoNative info)
    {
        const uint OpenReparsePoint = 0x00200000, BackupSemantics = 0x02000000;
        // Zero access does not enforce delete sharing. FILE_TRAVERSE protects
        // the verified directory without requiring permission to list it.
        const uint Traverse = 0x20;
        uint access = directory ? Traverse : (write ? 0xC0000000 : 0x80000000);
        SafeFileHandle handle = CreateFileW(name, access, write ? FileShare.Read : FileShare.ReadWrite,
            IntPtr.Zero, create ? FileMode.CreateNew : FileMode.Open,
            OpenReparsePoint | (directory ? BackupSemantics : 0), IntPtr.Zero);
        if (handle.IsInvalid)
        {
            int error = Marshal.GetLastWin32Error();
            handle.Dispose();
            if (error == 2) throw new FileNotFoundException();
            throw new IOException();
        }
        const uint IsDirectory = 0x10, IsLink = 0x400;
        if (!GetFileInformationByHandle(handle, out info) ||
            (info.Flags & IsLink) != 0 || ((info.Flags & IsDirectory) != 0) != directory ||
            (!directory && info.Links != 1))
        {
            handle.Dispose();
            throw new InvalidDataException();
        }
        return handle;
    }

    SafeFileHandle Open(Pins pins, bool write, bool initialize, out bool created)
    {
        created = false;
        if (pins.Work(work) != identity) throw new InvalidDataException();
        if (initialize && !CreateDirectoryW(folder, IntPtr.Zero) && Marshal.GetLastWin32Error() != 183)
            throw new IOException();
        pins.Pin(folder);
        FileInfoNative ignored;
        SafeFileHandle handle;
        string marker = path + ".initialized";
        try
        {
            handle = Acquire(path, false, write, false, out ignored);
        }
        catch (FileNotFoundException)
        {
            if (!initialize) throw;
            pins.Marker(marker, true);
            created = true;
            return Acquire(path, false, true, true, out ignored);
        }
        try
        {
            pins.Marker(marker, false);
            return handle;
        }
        catch
        {
            handle.Dispose();
            throw;
        }
    }

    static byte[] Read(FileStream file)
    {
        long length = file.Length;
        if (length > Limit || length % Record != 0) throw new InvalidDataException();
        byte[] data = new byte[(int)length];
        file.Position = 0;
        for (int offset = 0; offset < data.Length; )
        {
            int n = file.Read(data, offset, data.Length - offset);
            if (n <= 0) throw new EndOfStreamException();
            offset += n;
        }
        if (file.Length != length) throw new InvalidDataException();
        return data;
    }

    static bool Matches(byte[] source, int start, byte[] expected)
    {
        if (source.Length - start < expected.Length) return false;
        for (int i = 0; i < expected.Length; i++)
            if (source[start + i] != expected[i]) return false;
        return true;
    }

    internal bool Matches(byte[] expected)
    {
        bool ignored;
        using (Pins pins = new Pins())
        using (SafeFileHandle handle = Open(pins, false, false, out ignored))
        using (FileStream file = new FileStream(handle, FileAccess.Read))
        using (SHA256 sha = SHA256.Create())
            return Matches(sha.ComputeHash(Read(file)), 0, expected);
    }

    // Called under the independent disk mutex. Never hold the state mutex
    // across this read, write, flush or read-back.
    internal void Save(byte[] expected, bool enabled, Action<byte[]> publish)
    {
        bool initialize = expected == null;
        bool absent;
        using (Pins pins = new Pins())
        using (SafeFileHandle handle = Open(pins, true, initialize, out absent))
        using (FileStream file = new FileStream(handle, FileAccess.ReadWrite))
        using (SHA256 sha = SHA256.Create())
        {
            byte[] data = Read(file);
            byte[] fingerprint = sha.ComputeHash(data);
            if ((!absent && data.Length == 0) ||
                (expected != null && !Matches(fingerprint, 0, expected)))
                throw new InvalidDataException();

            byte[] previous = new byte[HashSize];
            for (int i = 0; i < data.Length; i += Record)
            {
                if (!Matches(data, i, header) || data[i + Prefix] > 1 ||
                    !Matches(data, i + Prefix + 1, previous))
                    throw new InvalidDataException();
                previous = sha.ComputeHash(data, i, Record - HashSize);
                if (!Matches(data, i + Record - HashSize, previous))
                    throw new InvalidDataException();
            }

            if (initialize && data.Length != 0 && data[data.Length - Record + Prefix] == 1)
            {
                publish(fingerprint);
                return;
            }
            if (data.Length > Limit - Record) throw new InvalidDataException();
            int start = data.Length;
            Array.Resize(ref data, start + Record);
            header.CopyTo(data, start);
            data[start + Prefix] = enabled ? (byte)1 : (byte)0;
            previous.CopyTo(data, start + Prefix + 1);
            sha.ComputeHash(data, start, Record - HashSize).CopyTo(data, start + Record - HashSize);
            // Fix the only admissible receipt before touching the file.
            byte[] planned = sha.ComputeHash(data);
            file.Write(data, start, Record);
            file.Flush(true);
            byte[] actual = Read(file);
            if (actual.Length != data.Length || !Matches(actual, 0, data)) throw new InvalidDataException();
            // Keep the verified handle pinned until publication. A concurrent
            // replacement of the pathname cannot slip between check and use.
            publish(planned);
        }
    }
}
