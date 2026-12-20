// Test-only bridge in an isolated build directory. Preserve the actual
// anonymous pipe handles and Windows job while executing current source.
using System;
using System.Diagnostics;
using System.IO;
using System.Threading;

static class SourceLauncher
{
    static void Relay(Stream source, Stream destination)
    {
        var data = new byte[4096];
        int count;
        while ((count = source.Read(data,0,data.Length)) != 0)
        {
            destination.Write(data,0,count);
            // A small status query must reach the service before we wait for its reply.
            destination.Flush();
        }
    }

    static int Main()
    {
        var start = new ProcessStartInfo(Runtime.Python, "-B -X dev -W error \"" + Runtime.MainPath + "\"");
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        start.RedirectStandardInput = start.RedirectStandardOutput = true;
        using (var child = Process.Start(start))
        {
            var input = new Thread(delegate()
            {
                try
                {
                    using (var destination = child.StandardInput.BaseStream)
                        Relay(Console.OpenStandardInput(), destination);
                }
                catch (IOException) { }
            }) { IsBackground = true };
            input.Start();
            Relay(child.StandardOutput.BaseStream, Console.OpenStandardOutput());
            child.WaitForExit();
            return child.ExitCode;
        }
    }
}
