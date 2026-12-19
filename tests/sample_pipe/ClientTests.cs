// Exercise the actual internal client from the verified desktop assembly.
// A separate AppDomain selects that bundle's core without copying any media tools.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Threading;

static class ClientTests
{
    const BindingFlags Flags = BindingFlags.Instance | BindingFlags.Static |
        BindingFlags.Public | BindingFlags.NonPublic;
    static Type requests;
    static object client, status;
    static string fingerprint, operation, stage = "load";

    static void Check(bool ok)
    {
        if (!ok) throw new InvalidDataException();
    }

    static T Field<T>(object reply, string key)
    {
        return (T)reply.GetType().GetField(key, Flags).GetValue(reply);
    }

    static object Exchange(string name, params object[] args)
    {
        stage = name;
        object request = requests.GetMethod(name, Flags).Invoke(null, args);
        return client.GetType().GetMethod("Sample", Flags).Invoke(client, new[] { request });
    }

    static string Id() { return Guid.NewGuid().ToString("N"); }

    static string State(object result)
    {
        Check(Field<bool>(result, "Ok"));
        Check(Field<string>(result, "Operation") == operation);
        return Field<string>(result, "State");
    }

    static void Query()
    {
        stage = "query";
        status = client.GetType().GetMethod("Query", Flags).Invoke(client, null);
        Check(Field<bool>(status, "Ok") && Field<bool>(status, "ReadOnly"));
        Check(Field<long>(status, "Revision") == 1 && Field<int>(status, "RecordingCount") == 1);
    }

    static object Wait(string expected, string interim)
    {
        var timer = Stopwatch.StartNew();
        while (timer.ElapsedMilliseconds < 30000)
        {
            object reply = Exchange("Poll", Id(), status, operation, fingerprint);
            string state = State(reply);
            if (state == expected) return reply;
            Check(state == interim);
            Thread.Sleep(20);
        }
        throw new TimeoutException();
    }

    static object Open(long? start, long first, long end, int count)
    {
        operation = Id();
        Check(State(Exchange("Open", operation, status, fingerprint, start)) == "running");
        object ready = Wait("ready", "running");
        stage = "metadata";
        Check(Field<long>(ready, "StartTicks") == first && Field<long>(ready, "StopTicks") == end);
        Check(Field<long>(ready, "FirstPts") == first && Field<string>(ready, "Fingerprint") == fingerprint);
        Check(Field<int>(ready, "Frames") == count && Field<int>(ready, "Stream") == 0);
        return ready;
    }

    static void Close(object ready)
    {
        var reply = Exchange("Close", Id(), status, operation);
        Check(State(reply) == "closing" || State(reply) == "closed");
        Wait("closed", "closing");
        var denied = Exchange("Block", Id(), status, ready, 0L, 1);
        Check(!Field<bool>(denied, "Ok") && Field<string>(denied, "Error") == "DENIED" &&
              Field<string>(denied, "Hint") == "expired" && Field<byte[]>(denied, "Data") == null);
    }

    static void Frame(object ready, long at, long expected)
    {
        var frame = Exchange("Frame", Id(), status, ready, at);
        Check(State(frame) == "frame" && Field<long>(frame, "Ticks") == at &&
              Field<long>(frame, "Pts") == expected && Field<int>(frame, "Stream") == 0 &&
              Field<string>(frame, "Fingerprint") == fingerprint);
    }

    static byte[] Read(object ready, long offset, int count)
    {
        object reply = Exchange("Block", Id(), status, ready, offset, count);
        Check(State(reply) == "block" && Field<long>(reply, "Offset") == offset &&
              Field<int>(reply, "Count") == count);
        byte[] bytes = Field<byte[]>(reply, "Data");
        Check(bytes.Length == count);
        return bytes;
    }

    static void Test(Assembly assembly)
    {
        const int limit = 262144;
        Query();
        var ready = Open(1010L, 60000L, 660000L, 300);
        long size = Field<long>(ready, "Size");
        Check(size > limit && size <= 64 * 1024 * 1024);
        using (var file = new FileStream("sample.mp4", FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None))
        {
            while (file.Position < size)
            {
                var bytes = Read(ready, file.Position, (int)Math.Min(size - file.Position, limit));
                file.Write(bytes, 0, bytes.Length);
            }
            stage = "range";
            var range = assembly.GetType("SampleRange", true).GetMethod("Parse", Flags).Invoke(null,
                new object[] { new string[] { "bytes=262143-262144" }, size });
            Check(Field<int>(range, "Status") == 206 && Field<long>(range, "First") == limit - 1 &&
                  Field<long>(range, "Length") == 2 && file.Length == size);
            var cross = Read(ready, Field<long>(range, "First"), (int)Field<long>(range, "Length"));
            file.Position = limit - 1;
            Check(cross[0] == file.ReadByte() && cross[1] == file.ReadByte());
        }
        Frame(ready, 0, 60000);
        Frame(ready, 599999, 358000);
        Frame(ready, 600000, 360000);
        Frame(ready, 1200000, 658000);
        Close(ready);
        var last = Open(null, 718000L, 720000L, 1);
        Frame(last, 4000, 718000);
        Close(last);
        Query();
    }

    static int Main(string[] args)
    {
        try
        {
            if (AppDomain.CurrentDomain.IsDefaultAppDomain())
            {
                var setup = new AppDomainSetup { ApplicationBase = Path.GetDirectoryName(args[0]) };
                var domain = AppDomain.CreateDomain("Sample", null, setup);
                return domain.ExecuteAssembly(Assembly.GetExecutingAssembly().Location, args);
            }
            var assembly = Assembly.LoadFrom(args[0]);
            requests = assembly.GetType("SampleRequest", true);
            fingerprint = Console.ReadLine();
            stage = "client";
            client = Activator.CreateInstance(assembly.GetType("CoreClient", true), Flags,
                null, new object[] { Path.GetFullPath("work") }, null);
            using ((IDisposable)client) { Test(assembly); }
            Check(!(bool)client.GetType().GetProperty("IsRunning", Flags).GetValue(client, null));
            Console.WriteLine("ok");
            return 0;
        }
        catch (Exception e)
        {
            Console.Error.WriteLine(stage + " " + e.GetBaseException().GetType().Name);
            return 1;
        }
    }
}
