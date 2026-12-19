using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using Microsoft.Win32.SafeHandles;

// Never call shell parsing, icon lookup or autocompletion on a typed path.
// The picker is a browser only. The core reopens and verifies the selection.
internal sealed class PickerFiles
{
    internal sealed class Entry
    {
        internal string Name;
        internal bool Folder;
    }

    internal string Location;
    internal bool File, Limited;
    internal readonly List<Entry> Entries = new List<Entry>();
    const uint FolderFlag = 0x10;
    const uint Forbidden = 2 | 4 | 0x400 | 0x1000 | 0x40000 | 0x400000;
    const int MaxEntries = 5000;

    [StructLayout(LayoutKind.Sequential)]
    struct Info
    {
        internal uint Flags, C1, C2, A1, A2, W1, W2, Volume, High, Low, Links, Id1, Id2;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct FindData
    {
        internal uint Flags, C1, C2, A1, A2, W1, W2, High, Low, Reserved0, Reserved1;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] internal string Name;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 14)] internal string Alternate;
    }

    [DllImport("kernel32.dll")]
    static extern uint GetLogicalDrives();
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern uint QueryDosDevice(string drive, StringBuilder device, int length);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern uint GetDriveType(string root);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern bool GetVolumeInformation(string root, IntPtr name, int size, IntPtr serial,
        IntPtr maximum, IntPtr flags, StringBuilder type, int length);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern SafeFileHandle CreateFile(string path, uint access, FileShare share,
        IntPtr security, uint creation, uint flags, IntPtr template);
    [DllImport("kernel32.dll")]
    static extern bool GetFileInformationByHandle(SafeFileHandle file, out Info info);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr FindFirstFile(string path, out FindData result);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool FindNextFile(IntPtr handle, out FindData result);
    [DllImport("kernel32.dll")]
    static extern bool FindClose(IntPtr handle);

    internal static string CheckPath(string raw)
    {
        if (String.IsNullOrEmpty(raw) || !Regex.IsMatch(raw, @"\A[A-Za-z]:\\") ||
            raw.Contains(@"\\") || raw.Length > 32760)
            throw new InvalidDataException();
        if (raw.Length == 3) return raw;
        string value = raw.TrimEnd('\\');
        DesktopProtocol.SelectionBody(value);
        return value;
    }

    internal static bool LocalDevice(string device)
    {
        return Regex.IsMatch(device, @"\A\\Device\\HarddiskVolume[0-9]+\z",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    }

    static bool FixedDrive(string root)
    {
        var device = new StringBuilder(1024);
        var type = new StringBuilder(64);
        // Query the local DOS namespace before any volume or file lookup.
        return QueryDosDevice(root.Substring(0, 2), device, device.Capacity) != 0 &&
            LocalDevice(device.ToString()) && GetDriveType(root) == 3 &&
            GetVolumeInformation(root, IntPtr.Zero, 0, IntPtr.Zero, IntPtr.Zero,
                IntPtr.Zero, type, type.Capacity) && type.ToString() == "NTFS";
    }

    static bool Video(string name)
    {
        return name.EndsWith(".mp4", StringComparison.OrdinalIgnoreCase) ||
               name.EndsWith(".mov", StringComparison.OrdinalIgnoreCase);
    }

    static string Native(string path) { return @"\\?\" + path; }

    static bool Pin(string path, Stack<SafeFileHandle> pins, bool leaf)
    {
        // Attribute queries alone do not participate in delete sharing.
        // Traverse ancestors without listing them. The leaf may be a file,
        // where the traverse bit means execute, so request read/list instead.
        const uint Traverse = 0x20, ReadDataOrListDirectory = 0x01, ReadAttributes = 0x80;
        uint access = leaf ? ReadDataOrListDirectory | ReadAttributes : Traverse;
        var handle = CreateFile(Native(path), access, FileShare.ReadWrite,
                                IntPtr.Zero, 3, 0x02300000, IntPtr.Zero);
        pins.Push(handle);
        Info info;
        if (handle.IsInvalid || !GetFileInformationByHandle(handle, out info) ||
            (info.Flags & Forbidden) != 0) throw new IOException();
        bool folder = (info.Flags & FolderFlag) != 0;
        if (!folder && info.Links != 1) throw new InvalidDataException();
        return folder;
    }

    internal static PickerFiles Read(string raw, CancellationToken stop)
    {
        stop.ThrowIfCancellationRequested();
        var result = new PickerFiles();
        if (raw == "")
        {
            result.Location = "";
            uint drives = GetLogicalDrives();
            for (int i = 0; i < 26; ++i)
            {
                stop.ThrowIfCancellationRequested();
                string root = (char)('A' + i) + @":\";
                if ((drives & (1u << i)) != 0 && FixedDrive(root))
                    result.Entries.Add(new Entry { Name = root, Folder = true });
            }
            return result;
        }
        string path = result.Location = CheckPath(raw);
        string drive = path.Substring(0, 3);
        if (!FixedDrive(drive)) throw new InvalidDataException();
        var pins = new Stack<SafeFileHandle>();
        try
        {
            for (int start = 3; start < path.Length; )
            {
                stop.ThrowIfCancellationRequested();
                int end = path.IndexOf('\\', start);
                bool folder = Pin(end == -1 ? path : path.Substring(0, end), pins, end == -1);
                if (!folder)
                {
                    if (end != -1 || !Video(path) || raw != path) throw new InvalidDataException();
                    result.File = true;
                    return result;
                }
                if (end == -1) break;
                start = end + 1;
            }
            result.List(stop);
            return result;
        }
        finally
        {
            while (pins.Count != 0) pins.Pop().Dispose();
        }
    }

    internal static string Child(string parent, string name)
    {
        return parent.Length == 0 || parent.EndsWith(@"\", StringComparison.Ordinal)
            ? parent + name : parent + @"\" + name;
    }

    void List(CancellationToken stop)
    {
        FindData row;
        var search = FindFirstFile(Native(Child(Location, "*")), out row);
        if (search == new IntPtr(-1))
        {
            if (Marshal.GetLastWin32Error() == 2) return;
            throw new IOException();
        }
        try
        {
            do
            {
                stop.ThrowIfCancellationRequested();
                bool folder = (row.Flags & FolderFlag) != 0;
                if ((row.Flags & Forbidden) != 0 || row.Name == "." || row.Name == ".." ||
                    (!folder && !Video(row.Name))) continue;
                if (Entries.Count >= MaxEntries) { Limited = true; break; }
                try { CheckPath(Child(Location, row.Name)); }
                catch (InvalidDataException) { continue; }
                Entries.Add(new Entry { Name = row.Name, Folder = folder });
            } while (FindNextFile(search, out row));
            if (!Limited && Marshal.GetLastWin32Error() != 18) throw new IOException();
        }
        finally { FindClose(search); }
        Entries.Sort(delegate(Entry a, Entry b) {
            if (a.Folder != b.Folder) return a.Folder ? -1 : 1;
            return StringComparer.CurrentCultureIgnoreCase.Compare(a.Name, b.Name);
        });
    }
}
