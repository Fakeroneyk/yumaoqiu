// Test-only pipe peer. Never linked into the desktop executable.
using System;
using System.IO;
using System.Text.RegularExpressions;
using System.Threading;

internal static class WorkerFixture
{
    public static int Main()
    {
        if (Environment.GetEnvironmentVariable("M0_PRIVATE") != null ||
            Environment.GetEnvironmentVariable("USERPROFILE") != null ||
            Path.GetFullPath(Environment.GetEnvironmentVariable("TEMP")) != Environment.CurrentDirectory)
            return 11;
        File.WriteAllText("pid.txt", System.Diagnostics.Process.GetCurrentProcess().Id.ToString());
        string mode = File.ReadAllText("mode.txt");
        string line;
        while ((line = Console.ReadLine()) != null)
        {
            if (mode == "lost") return 3;
            if (mode == "hang") Thread.Sleep(30000);
            var id = Regex.Match(line, "\"id\":\"([0-9a-z-]+)\"").Groups[1].Value;
            if (id == "") return 4;
            if (mode == "malformed") Console.WriteLine("not-json");
            else if (mode == "bad-id") Console.WriteLine("{\"id\":\"x\",\"ok\":false,\"error\":\"BUSY\",\"retry\":true,\"hint\":\"busy\"}");
            else if (mode == "denied") Console.WriteLine("{\"id\":\""+id+"\",\"ok\":false,\"error\":\"DENIED\",\"retry\":false,\"hint\":\"denied\"}");
            else
            {
                Console.Error.Write(new String('x', 70000));
                Console.WriteLine("{\"id\":\""+id+"\",\"ok\":true,\"rev\":2,\"result\":{\"archive\":\"1234567890abcdef1234567890abcdef\",\"readOnly\":true,\"recordings\":17}}");
            }
            Console.Out.Flush();
        }
        File.WriteAllText("eof.txt", "ok");
        return 0;
    }
}
