using Microsoft.Win32.SafeHandles;
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Threading;

// Console fixture only. Pause inside a real pin and again after its disposal.
// The parent probes NTFS independently while this process is still alive.
internal static class PinDesktop
{
    static void Pause(string state)
    {
        Console.WriteLine(state);
        Console.ReadLine();
    }

    static void Privacy(string path)
    {
        new PrivacyStateLog(path, new string('a', 32));
        Type pins = typeof(PrivacyStateLog).GetNestedType("Pins", BindingFlags.NonPublic);
        using (var held = (IDisposable)Activator.CreateInstance(pins, true))
        {
            pins.GetMethod("Work", BindingFlags.Instance | BindingFlags.NonPublic)
                .Invoke(held, new object[] { path });
            Pause("held");
        }
    }

    static bool Pin(string path, Stack<SafeFileHandle> handles, bool leaf)
    {
        var pin = typeof(PickerFiles).GetMethod("Pin", BindingFlags.Static | BindingFlags.NonPublic);
        // Keep the same test runnable against the old attributes-only implementation.
        object[] args = pin.GetParameters().Length == 2
            ? new object[] { path, handles }
            : new object[] { path, handles, leaf };
        return (bool)pin.Invoke(null, args);
    }

    static void Picker(string mode, string path)
    {
        bool file = mode == "file";
        if (PickerFiles.Read(path, CancellationToken.None).File != file)
            throw new InvalidOperationException();
        var handles = new Stack<SafeFileHandle>();
        try
        {
            if (!Pin(Path.GetDirectoryName(path), handles, false) ||
                Pin(path, handles, mode != "ancestor") == file)
                throw new InvalidOperationException();
            Pause("held");
        }
        finally
        {
            while (handles.Count != 0) handles.Pop().Dispose();
        }
    }

    static int Main(string[] args)
    {
        try
        {
            if (args[0] == "privacy") Privacy(args[1]);
            else Picker(args[0], args[1]);
            Pause("released");
        }
        catch (IOException)
        {
            // A pre-existing DELETE handle must fail in the normal entry point,
            // before any reflective call to the private pinning method.
            Pause("blocked");
        }
        catch (Exception error)
        {
            Console.WriteLine(error.GetType().Name);
            return 1;
        }
        return 0;
    }
}
