using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

// Isolated console worker. Only the test assembly has a scripted confirmation
// source, a persistence barrier or a command language.
internal static class PolicyFixture
{
    static int Compete(PrivacyPolicy policy)
    {
        const int clients = 8;
        for (int attempt = 0; attempt < 25; ++attempt)
        {
            int prompts = 0;
            Thread[] threads = new Thread[clients];
            using (Barrier launch = new Barrier(clients))
            using (CountdownEvent arrived = new CountdownEvent(clients))
            {
                for (int i = 0; i < clients; ++i)
                {
                    threads[i] = new Thread(delegate()
                    {
                        launch.SignalAndWait();
                        bool prompted = false;
                        policy.RelaxAsync(delegate
                        {
                            prompted = true;
                            Interlocked.Increment(ref prompts);
                            arrived.Signal();
                            arrived.Wait();
                            return false;
                        }).Wait();
                        if (!prompted) arrived.Signal();
                    });
                    threads[i].Start();
                }
                foreach (Thread thread in threads) thread.Join();
                if (prompts != 1) return prompts;
            }
        }
        return 1;
    }

    static void Reply(string data)
    {
        Console.WriteLine(data);
        Console.Out.Flush();
    }

    static int Main(string[] args)
    {
        string work = args[0];
        string archive = args[1];
        if (args[2] == "block")
        {
            using (Mutex disk = new Mutex(false, new PrivacyStateLog(work, archive).DiskKey))
            {
                if (!disk.WaitOne(5000)) return 1;
                Reply("blocked");
                Console.ReadLine();
                disk.ReleaseMutex();
            }
            return 0;
        }

        int ui = Thread.CurrentThread.ManagedThreadId;
        Task<string> pending = null;
        using (PrivacyPolicy policy = PrivacyPolicy.Open(work, archive, args[2] == "reader"))
        {
            Reply(policy.Inspect());
            for (string line; (line = Console.ReadLine()) != null; )
            {
                switch (line)
                {
                    case "status": Reply(policy.Inspect()); break;
                    case "compete": Reply(Compete(policy).ToString()); break;
                    case "on": Reply(policy.TightenAsync().Result); break;
                    case "off":
                        int count = 0;
                        pending = policy.RelaxAsync(delegate
                        {
                            if (++count != 1 || ui != Thread.CurrentThread.ManagedThreadId)
                                throw new InvalidOperationException();
                            Reply("confirm");
                            string answer = Console.ReadLine();
                            if (answer == "dispose") policy.Dispose();
                            if (answer == "throw") throw new IOException();
                            return answer != "no";
                        });
                        Reply("returned");
                        break;
                    case "wait": Reply(pending.Result); break;
                    case "start": pending = policy.TightenAsync(); Reply("returned"); break;
                    case "dispose": policy.Dispose(); Reply(policy.Inspect()); break;
                    default: return 2;
                }
            }
        }
        return 0;
    }
}
