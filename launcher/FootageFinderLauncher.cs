using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

internal static class FootageFinderLauncher
{
    private const string AppTitle = "Footage Finder AI";

    [STAThread]
    private static int Main(string[] args)
    {
        string appDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        string scriptPath = Path.Combine(appDir, "main.py");

        if (!File.Exists(scriptPath))
        {
            ShowError("Khong tim thay main.py trong thu muc:\n" + appDir);
            return 1;
        }

        LaunchTarget target = FindPython(appDir);
        if (target == null)
        {
            ShowError(
                "Khong tim thay Python de chay Footage Finder AI.\n\n" +
                "Launcher da thu:\n" +
                "- .venv\\Scripts\\pythonw.exe\n" +
                "- runtime\\python\\pythonw.exe\n" +
                "- py.exe\n" +
                "- pythonw.exe\n" +
                "- python.exe");
            return 1;
        }

        try
        {
            ProcessStartInfo startInfo = new ProcessStartInfo
            {
                FileName = target.FileName,
                Arguments = BuildArguments(target.ArgumentsPrefix, scriptPath, args),
                WorkingDirectory = appDir,
                UseShellExecute = false,
                CreateNoWindow = true
            };

            Process.Start(startInfo);
            return 0;
        }
        catch (Exception ex)
        {
            ShowError("Khong mo duoc Footage Finder AI:\n" + ex.Message);
            return 1;
        }
    }

    private static string BuildArguments(string prefix, string scriptPath, string[] args)
    {
        StringBuilder builder = new StringBuilder();
        builder.Append(prefix);
        builder.Append(Quote(scriptPath));

        foreach (string arg in args)
        {
            builder.Append(' ');
            builder.Append(Quote(arg));
        }

        return builder.ToString();
    }

    private static LaunchTarget FindPython(string appDir)
    {
        string[] localCandidates =
        {
            Path.Combine(appDir, ".venv", "Scripts", "pythonw.exe"),
            Path.Combine(appDir, ".venv", "Scripts", "python.exe"),
            Path.Combine(appDir, "runtime", "python", "pythonw.exe"),
            Path.Combine(appDir, "runtime", "python", "python.exe")
        };

        foreach (string candidate in localCandidates)
        {
            if (File.Exists(candidate))
            {
                return new LaunchTarget(candidate, "");
            }
        }

        string pyLauncher = FindOnPath("py.exe");
        if (pyLauncher != null)
        {
            return new LaunchTarget(pyLauncher, "-3 ");
        }

        string pythonw = FindOnPath("pythonw.exe");
        if (pythonw != null)
        {
            return new LaunchTarget(pythonw, "");
        }

        string python = FindOnPath("python.exe");
        if (python != null)
        {
            return new LaunchTarget(python, "");
        }

        return null;
    }

    private static string FindOnPath(string executableName)
    {
        string pathValue = Environment.GetEnvironmentVariable("PATH") ?? "";
        foreach (string rawDir in pathValue.Split(Path.PathSeparator))
        {
            string dir = rawDir.Trim();
            if (dir.Length == 0)
            {
                continue;
            }

            try
            {
                string fullPath = Path.Combine(dir, executableName);
                if (File.Exists(fullPath))
                {
                    return fullPath;
                }
            }
            catch
            {
                // Bỏ qua các mục PATH bị sai định dạng.
            }
        }

        string windowsDir = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
        string pyPath = Path.Combine(windowsDir, executableName);
        return File.Exists(pyPath) ? pyPath : null;
    }

    private static string Quote(string value)
    {
        return "\"" + value.Replace("\"", "\\\"") + "\"";
    }

    private static void ShowError(string message)
    {
        MessageBox.Show(message, AppTitle, MessageBoxButtons.OK, MessageBoxIcon.Error);
    }

    private sealed class LaunchTarget
    {
        public LaunchTarget(string fileName, string argumentsPrefix)
        {
            FileName = fileName;
            ArgumentsPrefix = argumentsPrefix;
        }

        public string FileName { get; private set; }
        public string ArgumentsPrefix { get; private set; }
    }
}
