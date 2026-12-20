using System;
using System.IO;
using System.Globalization;

static class Probe
{
    public static int Main()
    {
        string line;
        while ((line = Console.ReadLine()) != null)
        {
            var parts = line.Split(' ');
            var status = new StatusReply { Ok = true, ArchiveId = new string('a', 32), Revision = 40 };
            string op = new string('b', 32), id = parts[0] == "initial" ? op : new string('c', 32);
            long? parent = parts[2] == "-" ? (long?)null : long.Parse(parts[2], CultureInfo.InvariantCulture);
            try
            {
                var q = new CameraQuery(status, new string('d', 64), parts[1], parent,
                    long.Parse(parts[3], CultureInfo.InvariantCulture), int.Parse(parts[4], CultureInfo.InvariantCulture));
                using (var stream = new MemoryStream(Convert.FromBase64String(parts[5])))
                {
                    var page = DesktopProtocol.ReadCamera(stream, q, op, id);
                    Console.WriteLine(page.State);
                }
            }
            catch (InvalidDataException) { Console.WriteLine("invalid"); }
        }
        return 0;
    }
}
