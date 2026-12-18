// A test-only process deliberately keeping its query handle open past stdin EOF.
using System;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;

internal static class Blocked
{
    [DllImport("kernel32.dll")] static extern bool QueryInformationJobObject(
        IntPtr job, int type, [Out] byte[] buffer, int length, IntPtr returned);

    public static int Main(string[] args)
    {
        if (args.Length != 1) return 1;
        var job = new IntPtr(long.Parse(args[0], CultureInfo.InvariantCulture));
        var accounting = new byte[48];
        if (!QueryInformationJobObject(job, 1, accounting, accounting.Length, IntPtr.Zero)) return 2;
        File.WriteAllText("held-" + Guid.NewGuid().ToString("N") + ".flag", "1");
        Thread.Sleep(30000);
        return 3;
    }
}
