using System;

internal static class Worker
{
    static int Main(string[] args)
    {
        if (args.Length != 0 || Environment.GetEnvironmentVariable("RL_TEST_PARENT_ONLY") != null)
            return 6;
        using (var target = new MemorySink(Environment.CurrentDirectory))
        {
            bool sent = SendTransfer.Run(target);
            target.Finish();
            return sent ? 0 : 2;
        }
    }
}
