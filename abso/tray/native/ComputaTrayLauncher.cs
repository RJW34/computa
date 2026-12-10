// ComputaTrayLauncher.cs - Native Win32 GUI-subsystem launcher for computa tray.
// Compiled with csc.exe /target:winexe into abso/tray/computa-tray.exe.
// Starts ABSO-Tray.ps1 completely hidden (no console window flash, no deprecated wscript.exe/VBScript).

using System;
using System.Diagnostics;
using System.IO;
using System.Text.RegularExpressions;
using System.Windows.Forms;

internal static class Program
{
    private static readonly Regex SafeTokenRegex = new Regex("^[A-Za-z0-9_-]{1,64}$", RegexOptions.Compiled);

    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string scriptPath = Path.Combine(baseDir, "ABSO-Tray.ps1");
            if (!File.Exists(scriptPath))
            {
                MessageBox.Show(
                    "computa tray script not found:\n" + scriptPath,
                    "computa",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return 1;
            }

            string extraArgs = " -Hidden";
            for (int i = 0; i < args.Length; i++)
            {
                if (string.Equals(args[i], "-RestartToken", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                {
                    string candidate = (args[i + 1] ?? string.Empty).Trim();
                    if (SafeTokenRegex.IsMatch(candidate))
                    {
                        extraArgs += " -RestartToken \"" + candidate + "\"";
                    }
                    i++;
                }
            }

            string psExe = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.System),
                "WindowsPowerShell",
                "v1.0",
                "powershell.exe"
            );
            if (!File.Exists(psExe))
            {
                psExe = "powershell.exe";
            }

            ProcessStartInfo psi = new ProcessStartInfo
            {
                FileName = psExe,
                Arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File \"" + scriptPath + "\"" + extraArgs,
                WorkingDirectory = baseDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden
            };

            Process.Start(psi);
            return 0;
        }
        catch (Exception ex)
        {
            MessageBox.Show(
                "Failed to launch computa tray:\n" + ex.Message,
                "computa",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return 1;
        }
    }
}
