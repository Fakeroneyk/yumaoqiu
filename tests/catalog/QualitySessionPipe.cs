// Each launch loads the verified desktop assembly and opens a new packaged core.
// Only synthetic input. No WebView, playback device, or simulated pipe replies.
using System;
using System.Collections;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Threading;

static class QualitySessionPipe
{
    const BindingFlags Flags = BindingFlags.Instance | BindingFlags.Static |
        BindingFlags.Public | BindingFlags.NonPublic;
    static readonly string[] First = { "good", "keep", "adjust", "good" };
    static readonly string[] Second = { "unknown", "adjust", "good", "keep" };
    static readonly string[] Original = { "good", "unknown", "adjust", "good" };
    static readonly string[] Restored = { "unknown", "adjust", "good", "good" };
    static Assembly desktop;
    static object client, status, pending;
    static string work, archive, fingerprint, operation, stage = "load";
    static string trace, lookupId;
    static int lookups, saves;

    static void Check(bool ok)
    {
        if (!ok) throw new InvalidDataException();
    }

    static string Id() { return Guid.NewGuid().ToString("N"); }

    static object Create(string name, params object[] values)
    {
        stage = name;
        return Activator.CreateInstance(desktop.GetType(name, true), Flags, null, values, null);
    }

    static object Call(object receiver, string method, params object[] values)
    {
        stage = method;
        return receiver.GetType().GetMethod(method, Flags).Invoke(receiver, values);
    }

    static T Get<T>(object item, string name)
    {
        stage = item.GetType().Name + "." + name;
        var field = item.GetType().GetField(name, Flags);
        if (field != null) return (T)field.GetValue(item);
        return (T)item.GetType().GetProperty(name, Flags).GetValue(item, null);
    }

    static void Reject(object receiver, string method, params object[] values)
    {
        try { Call(receiver, method, values); }
        catch (TargetInvocationException ex)
        {
            if (!(ex.InnerException is InvalidOperationException || ex.InnerException is InvalidDataException))
                throw;
            Console.WriteLine("rejected " + method);
            return;
        }
        throw new InvalidDataException();
    }

    static string Digest(byte[] data)
    {
        using (var hash = SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(data)).Replace("-", "").ToLowerInvariant();
    }

    static void Cut(byte[] request)
    {
        Check(lookups == 1 && ((trace == "before" && saves == 0) || (trace == "reply" && saves == 1)));
        Check(request.SequenceEqual(Read()) && Get<int>(pending, "Recordings") == 2);
        Console.WriteLine("request " + Convert.ToBase64String(request));
        Console.WriteLine("cut " + trace);
        Console.Out.Flush();
        Environment.Exit(trace == "before" ? 73 : 74);
    }

    static T Bind<T>(string name)
    {
        return (T)(object)Delegate.CreateDelegate(typeof(T), client, client.GetType().GetMethod(name, Flags));
    }

    // Close the delegates over the packaged assembly's internal types. Only
    // Quality is wrapped, at its actual call and return boundaries.
    static object TracedSession<TStatus, TClip, TPage, TWrite, TReceipt>()
    {
        var query = Bind<Func<TStatus>>("Query");
        var history = Bind<Func<TStatus, string, TClip, int, TPage>>("History");
        var quality = Bind<Func<TWrite, bool, TStatus, TReceipt>>("Quality");
        Func<TWrite, bool, TStatus, TReceipt> exchange = (request, lookup, current) =>
        {
            byte[] wire = (byte[])Call(request, "Request", lookup);
            string id = Get<string>(request, "Id");
            if (lookup)
            {
                Check(lookups == 0 && saves == 0 && Get<bool>(request, "Recovered"));
                lookupId = id;
            }
            else
            {
                Check((trace == "before" || trace == "reply") && lookups == 1 && saves == 0);
                Check(id != lookupId && !Get<bool>(request, "Recovered") && Get<long>(request, "Revision") == 43);
                if (trace == "before") Cut(wire);
                else Check(wire.SequenceEqual(Read()));
            }
            string direction = lookup ? "lookup" : "save";
            Console.WriteLine("enter " + direction + " " + Digest(wire));
            if (lookup) ++lookups; else ++saves;
            var receipt = quality(request, lookup, current);
            string state = Get<string>(receipt, "State");
            Console.WriteLine("done " + direction + " " + state);
            if (!lookup)
            {
                Check(trace == "reply" && state == "saved" && Get<long>(receipt, "Revision") == 44);
                Cut(wire);
            }
            return receipt;
        };
        return Create("QualitySession", work, status, query, history, exchange, null, Get<object>(client, "QualityGate"));
    }

    static object Session()
    {
        if (trace == null) return Create("QualitySession", client, work, status);
        var factory = typeof(QualitySessionPipe).GetMethod("TracedSession", Flags);
        return factory.MakeGenericMethod(desktop.GetType("StatusReply", true), desktop.GetType("HistoryClip", true),
            desktop.GetType("HistoryPage", true), desktop.GetType("QualityWrite", true),
            desktop.GetType("QualityReceipt", true)).Invoke(null, null);
    }

    static byte[] Read() { return (byte[])Call(pending, "Read"); }

    static object Query(long rev, int count, bool reader)
    {
        object reply = Call(client, "Query");
        Check(Get<bool>(reply, "Ok") && Get<string>(reply, "ArchiveId") == archive);
        Check(Get<bool>(reply, "ReadOnly") == reader && Get<long>(reply, "Revision") == rev);
        Check(Get<int>(reply, "RecordingCount") == count);
        return reply;
    }

    static object Sample(string action, params object[] args)
    {
        stage = action;
        object request = desktop.GetType("SampleRequest", true).GetMethod(action, Flags).Invoke(null, args);
        object reply = Call(client, "Sample", request);
        Check(Get<bool>(reply, "Ok") && Get<string>(reply, "Operation") == operation);
        return reply;
    }

    static object Wait(string expected, string interim)
    {
        var elapsed = Stopwatch.StartNew();
        while (elapsed.ElapsedMilliseconds < 30000)
        {
            object reply = Sample("Poll", Id(), status, operation, fingerprint);
            string state = Get<string>(reply, "State");
            if (state == expected) return reply;
            Check(state == interim);
            Thread.Sleep(20);
        }
        throw new TimeoutException();
    }

    static void Clip(object clip)
    {
        Check(Get<long>(clip, "StartTicks") == 60000 && Get<long>(clip, "StopTicks") == 180000);
        Check(Get<long>(clip, "FirstPts") == 60000 && Get<int>(clip, "Frames") == 20);
        Check(Get<int>(clip, "Stream") == 0);
    }

    static object Observe(object session, string mode)
    {
        operation = Id();
        object open = Sample("Open", operation, status, fingerprint, 1000L);
        Check(Get<string>(open, "State") == "running");
        object ready = Wait("ready", "running");
        Clip(ready);
        Check(Get<string>(ready, "Fingerprint") == fingerprint);
        int size = (int)Get<long>(ready, "Size");
        Check(size > 0 && size <= 262144);
        object block = Sample("Block", Id(), status, ready, 0L, size);
        byte[] data = Get<byte[]>(block, "Data");
        Check(Get<string>(block, "State") == "block" && Get<int>(block, "Count") == size &&
              Get<long>(block, "Offset") == 0 && data.Length == size);
        string digest = Digest(data);
        Array.Clear(data, 0, data.Length);
        object frame = Sample("Frame", Id(), status, ready, 0L);
        Check(Get<string>(frame, "State") == "frame" && Get<long>(frame, "Ticks") == 0 &&
              Get<long>(frame, "Pts") == 60000 && Get<int>(frame, "Stream") == 0 &&
              Get<string>(frame, "Fingerprint") == fingerprint);
        bool first = mode == "first";
        if (mode == "ordinary")
        {
            object later = Sample("Frame", Id(), status, ready, 12000L);
            Check(Get<long>(later, "Pts") == 66000);
            Reject(Session(), "Begin", ready, later, First, true);
            Reject(Session(), "Begin", ready, frame, First, false);
        }
        else if (mode == "reader")
            Reject(session, "Begin", ready, frame, Second, false);
        else
        {
            string[] choices = (string[])(first ? First : Second).Clone();
            Call(session, "Begin", ready, frame, choices, first);
            choices[0] = "adjust"; // Later draft changes must not enter the comparison or request.
        }
        object closed = Sample("Close", Id(), status, operation);
        string phase = Get<string>(closed, "State");
        if (phase == "closing") closed = Wait("closed", "closing");
        Check(Get<string>(closed, "State") == "closed");
        Console.WriteLine("sample " + operation + " " + size + " " + digest + " " + phase);
        if (mode == "reader" || mode == "ordinary" || mode == "legacy" || mode == "labels")
        {
            Reject(session, "AfterClose", closed);
            return null;
        }
        return Call(session, "AfterClose", closed);
    }

    static IList History(int offset)
    {
        object page = Call(client, "History", status, fingerprint, null, offset);
        Check(Get<bool>(page, "Supported") && Get<long>(page, "Total") == 41);
        IList rows = Get<IList>(page, "Rows");
        Check(rows.Count == 20);
        return rows;
    }

    static object Target()
    {
        IList rows = History(20);
        object target = rows[19];
        Clip(Get<object>(target, "Clip"));
        Check(Get<long>(target, "Version") == 4 && Get<string[]>(target, "Answers").SequenceEqual(Restored));
        return target;
    }

    static void Compare(object comparison, long version, bool restore)
    {
        Check(Get<long>(comparison, "Version") == version && Get<long>(comparison, "Restore") == (restore ? 4 : 0));
        Check(Get<bool>(comparison, "Changed"));
        string[] empty = { "unknown", "unknown", "unknown", "unknown" };
        Check(Get<string[]>(comparison, "Before").SequenceEqual(version == 0 ? empty : Original));
        Check(Get<long[]>(comparison, "Origins").SequenceEqual(version == 0 ? new long[4] : new long[] { 2, 0, 2, 2 }));
        Check(Get<string[]>(comparison, "Choices").SequenceEqual(restore ? Restored : version == 0 ? First : Second));
        Check(Get<string[]>(comparison, "After").SequenceEqual(version == 0 ? Original : Restored));
        if (restore)
            Check(Get<long[]>(comparison, "RestoredOrigins").SequenceEqual(new long[] { 0, 4, 4, 2 }));
    }

    static void Save(object session, object comparison, long revision)
    {
        Check(Read() == null);
        object outcome = Call(session, "Commit", comparison);
        Check(Get<string>(outcome, "State") == "saved" && Get<long>(outcome, "Revision") == revision);
        byte[] request = Read();
        Reject(session, "Commit", comparison);
        Check(request.SequenceEqual(Read()));
        // The parent compares the bytes to an independent body and to disk in memory.
        Console.WriteLine("request " + Convert.ToBase64String(request));
    }

    static void Lookup(object session, string expected, long revision, bool reader, bool hold)
    {
        byte[] original = Read();
        Check(original != null);
        object outcome = Call(session, "Lookup");
        Check(Get<string>(outcome, "State") == expected && Get<long>(outcome, "Revision") == revision);
        Check(original.SequenceEqual(Read()));
        if (expected == "absent")
        {
            Check(Get<string>(outcome, "Fingerprint") == fingerprint);
            Clip(Get<object>(outcome, "Clip"));
            Check(Get<long>(outcome, "Version") == 23 && Get<long>(outcome, "Restore") == 4);
            Check(Get<string[]>(outcome, "Choices").SequenceEqual(Restored));
        }
        if (reader)
        {
            Reject(session, "Acknowledge", outcome);
            Check(original.SequenceEqual(Read()));
        }
        else if (!hold)
        {
            Call(session, "Acknowledge", outcome);
            Check(Read() == null && Get<string>(Call(Session(), "Lookup"), "State") == "none");
        }
        Console.WriteLine("request " + Convert.ToBase64String(original));
    }

    static void Run(string mode, long rev, int count, bool reader)
    {
        status = Query(rev, count, reader);
        pending = Create("QualityPending", work, archive, reader);
        object session = Session();
        if (mode == "incomplete")
        {
            byte[] request = Read();
            object outcome = Call(session, "Lookup");
            Check(reader && Get<string>(outcome, "State") == "failed" && Get<string>(outcome, "Hint") == "archive");
            Reject(session, "Acknowledge", outcome);
            Check(request.SequenceEqual(Read()));
            Console.WriteLine("request " + Convert.ToBase64String(request));
        }
        else if (mode == "saved" || mode == "absent" || mode == "restored" || mode == "second-saved" ||
                 mode == "hold-absent" || mode == "hold-saved")
        {
            long receipt = mode == "saved" ? 2 : rev;
            bool absent = mode == "absent" || mode == "hold-absent";
            Lookup(session, absent ? "absent" : "saved", receipt, reader, mode == "hold-absent" || mode == "hold-saved");
            Check(Get<long>(status, "Revision") == rev && Get<int>(status, "RecordingCount") == count);
        }
        else if (mode == "publish")
        {
            // Stop at the durable boundary before sending an otherwise valid restore.
            object target = Target();
            object write = Create("QualityWrite", Id(), status, fingerprint, Get<object>(target, "Clip"),
                23L, Get<string[]>(target, "Answers"), null, 4L);
            byte[] request = (byte[])Call(write, "Request", false);
            Check(Read() == null);
            Call(pending, "Publish", request, Get<int>(status,"RecordingCount"));
            Check(request.SequenceEqual(Read()));
            Console.WriteLine("request " + Convert.ToBase64String(request));
        }
        else if (mode == "transfer")
        {
            byte[] old = Read();
            Check(!reader && old != null);
            object prior = Call(session, "Lookup");
            Check(Get<string>(prior, "State") == "absent" && Get<long>(prior, "Restore") == 4);
            Check(Get<string>(prior, "Fingerprint") == fingerprint && Get<long>(prior, "Version") == 23);
            Clip(Get<object>(prior, "Clip"));
            Check(Get<string[]>(prior, "Choices").SequenceEqual(Restored));
            Call(session, "Refresh", prior);
            object next = Session();
            object comparison = Call(next, "Restore", fingerprint, Target());
            Compare(comparison, 23, true);
            Call(session, "Refresh", prior);
            Check(old.SequenceEqual(Read()));
            object saved = Call(next, "CommitRestore", comparison, session, prior);
            ++rev;
            Check(Get<string>(saved, "State") == "saved" && Get<long>(saved, "Revision") == rev);
            byte[] request = Read();
            Check(request != null && !old.SequenceEqual(request));
            Reject(session, "Acknowledge", prior);
            Reject(next, "CommitRestore", comparison, session, prior);
            Check(request.SequenceEqual(Read()));
            Console.WriteLine("request " + Convert.ToBase64String(request));
        }
        else if (mode == "restore" || mode == "blocked")
        {
            object target = Target();
            if (reader) Reject(session, "Restore", fingerprint, target);
            else
            {
                object comparison = Call(session, "Restore", fingerprint, target);
                Compare(comparison, 23, true);
                if (mode == "blocked")
                {
                    byte[] request = Read();
                    bool blocked = false;
                    try { Call(session, "Commit", comparison); }
                    catch (TargetInvocationException ex)
                    {
                        if (!(ex.InnerException is IOException)) throw;
                        blocked = true;
                    }
                    Check(blocked && request.SequenceEqual(Read()));
                    Console.WriteLine("rejected Commit");
                }
                else Save(session, comparison, ++rev);
            }
        }
        else
        {
            if (mode == "hidden")
            {
                IList rows = History(0);
                for (int i = 0; i < rows.Count; ++i)
                {
                    Check(Get<long>(rows[i], "Version") == 43 - i);
                    Check(Get<long>(Get<object>(rows[i], "Clip"), "StartTicks") == 0);
                }
            }
            object comparison = Observe(session, mode);
            if (comparison != null)
            {
                long version = mode == "first" ? 0 : mode == "second" ? 2 : 23;
                Compare(comparison, version, false);
                if (mode == "hidden")
                {
                    Call(session, "Cancel");
                    Reject(session, "Commit", comparison);
                    Check(Read() == null);
                }
                else Save(session, comparison, ++rev);
            }
            else Check(Read() == null);
        }
        if (trace != null) Check(trace == "trace" && lookups == 1 && saves == 0);
        Query(rev, count, reader);
    }

    static int Main(string[] args)
    {
        try
        {
            Check(args.Length == 5 || args.Length == 6);
            if (AppDomain.CurrentDomain.IsDefaultAppDomain())
            {
                var setup = new AppDomainSetup { ApplicationBase = Path.GetDirectoryName(args[0]) };
                var domain = AppDomain.CreateDomain("Quality", null, setup);
                return domain.ExecuteAssembly(Assembly.GetExecutingAssembly().Location, args);
            }
            string mode = args[1];
            long rev = long.Parse(args[2]);
            int count = int.Parse(args[3]);
            bool reader = bool.Parse(args[4]);
            bool hold = mode == "hold-absent" || mode == "hold-saved";
            if (args.Length == 6)
            {
                trace = args[5];
                if (trace == "before" || trace == "reply")
                    Check(mode == "transfer" && rev == 43 && count == 2 && !reader);
                else
                    Check(trace == "trace" && (mode == "absent" || mode == "restored" ||
                          (mode == "incomplete" && reader) || (hold && !reader)));
            }
            else Check(!hold);
            desktop = Assembly.LoadFrom(args[0]);
            fingerprint = Console.ReadLine();
            archive = Console.ReadLine();
            work = Path.GetFullPath("work");
            client = Create("CoreClient", work);
            using ((IDisposable)client)
                Run(mode, rev, count, reader);
            Check(!Get<bool>(client, "IsRunning"));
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
