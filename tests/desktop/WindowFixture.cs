// Diagnostic entry and listener for isolated negative tests. Not part of the product.
using System;
using System.IO;
using System.Windows.Forms;

internal static class AppDiagnostics
{
    public static void Protection(string snapshot)
    {
        if (!snapshot.Contains("\"enabled\":true") || !snapshot.Contains("\"canRelax\":false"))
            throw new InvalidDataException();
        File.WriteAllText("protection.txt","ok");
    }
    public static void Error(string code) { File.WriteAllText("failure.txt", code); }
    public static void Ready(string archiveId, bool readOnly, int count)
    {
        if (archiveId != "1234567890abcdef1234567890abcdef" || !readOnly || count != 17 ||
            !File.Exists("protection.txt") || PrivacyPolicy.Openings != 1 ||
            PrivacyPolicy.Attempts != 0 || PrivacyPolicy.Tightens != 0)
            throw new InvalidDataException();
        File.WriteAllText("ready.txt","ok");
    }

    [STAThread]
    public static int Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        return StudioWindow.Run(Directory.CreateDirectory("profile").FullName,
                               Environment.CurrentDirectory,true);
    }
}
