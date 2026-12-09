using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

// A project-local OpenSSH adapter. Passwords remain DPAPI-protected on Windows.
internal static class OakestraSsh
{
    static readonly string Folder = AppDomain.CurrentDomain.BaseDirectory;
    static readonly string Store = new DirectoryInfo(Folder).Name.StartsWith("bin-") ? Directory.GetParent(Folder.TrimEnd(Path.DirectorySeparatorChar)).FullName : Folder;
    static readonly byte[] Entropy = Encoding.UTF8.GetBytes("Oakestra password SSH v1");
    static Dictionary<string, string> Hosts()
    {
        return new JavaScriptSerializer().Deserialize<Dictionary<string, string>>(File.ReadAllText(Path.Combine(Store, "hosts.json")));
    }
    static string Ip(string value, Dictionary<string, string> hosts)
    {
        value = value.Trim('[', ']');
        string ip;
        if (hosts.TryGetValue(value, out ip)) return ip;
        return hosts.Values.Contains(value) ? value : null;
    }
    static string Key(string ip)
    {
        using (var sha = SHA256.Create()) return String.Concat(sha.ComputeHash(Encoding.UTF8.GetBytes(ip)).Select(b => b.ToString("x2")));
    }
    static string Password(string ip)
    {
        byte[] plain = ProtectedData.Unprotect(Convert.FromBase64String(File.ReadAllText(Path.Combine(Store, "root_" + Key(ip) + ".dpapi"))), Entropy, DataProtectionScope.CurrentUser);
        try { return Encoding.UTF8.GetString(plain); }
        finally { Array.Clear(plain, 0, plain.Length); }
    }
    static string Destination(string[] args, bool scp, Dictionary<string, string> hosts)
    {
        if (scp)
        {
            foreach (string arg in args)
            {
                string target = arg.Split(':')[0];
                if (target.StartsWith("root@")) target = target.Substring(5);
                string ip = Ip(target, hosts);
                if (arg.Contains(":") && ip != null) return ip;
            }
            return null;
        }
        const string withArgument = "BbcDEeFIiJLlmOopQRSWw";
        for (int index = 0; index < args.Length; index++)
        {
            string arg = args[index];
            if (arg == "--") { if (++index >= args.Length) return null; arg = args[index]; }
            else if (arg.StartsWith("-"))
            {
                if (arg.Length == 2 && withArgument.IndexOf(arg[1]) >= 0) index++;
                continue;
            }
            if (arg.StartsWith("root@")) arg = arg.Substring(5);
            return Ip(arg, hosts);
        }
        return null;
    }
    static string Quote(string value)
    {
        if (value.Length > 0 && !Regex.IsMatch(value, "[\\s\"]")) return value;
        return "\"" + Regex.Replace(Regex.Replace(value, "(\\\\*)\"", "$1$1\\\""), "(\\\\+)$", "$1$1") + "\"";
    }
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern IntPtr CreateJobObject(IntPtr security, string name);
    [DllImport("kernel32.dll")] static extern bool SetInformationJobObject(IntPtr job, int infoClass, IntPtr info, uint length);
    [DllImport("kernel32.dll")] static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    static IntPtr ChildJob(Process child)
    {
        IntPtr job = CreateJobObject(IntPtr.Zero, null);
        int size = IntPtr.Size == 8 ? 144 : 112;
        IntPtr data = Marshal.AllocHGlobal(size);
        try
        {
            Marshal.Copy(new byte[size], 0, data, size);
            Marshal.WriteInt32(data, 16, 0x2000); // Kill the SSH child if its adapter is terminated.
            if (job == IntPtr.Zero || !SetInformationJobObject(job, 9, data, (uint)size) || !AssignProcessToJobObject(job, child.Handle))
            { if (job != IntPtr.Zero) CloseHandle(job); return IntPtr.Zero; }
            return job;
        }
        finally { Marshal.FreeHGlobal(data); }
    }
    public static int Main(string[] args)
    {
        try
        {
            Console.OutputEncoding = new UTF8Encoding(false);
            var hosts = Hosts();
            string name = Path.GetFileNameWithoutExtension(Process.GetCurrentProcess().MainModule.FileName).ToLowerInvariant();
            if (name == "oakestra-askpass")
            {
                string ip = Ip(Environment.GetEnvironmentVariable("OAK_SSH_IP") ?? "", hosts);
                string prompt = args.Length == 1 ? args[0] : "";
                if (ip == null || !Regex.IsMatch(prompt, @"password:\s*$", RegexOptions.IgnoreCase) || prompt.Contains("\n")) return 2;
                Match identity = Regex.Match(prompt, @"^(?<user>[^@\s]+)@(?<host>[^\s']+)'s password:\s*$", RegexOptions.IgnoreCase);
                if (identity.Success && (identity.Groups["user"].Value != "root" || Ip(identity.Groups["host"].Value, hosts) != ip)) return 2;
                if (!identity.Success && !Regex.IsMatch(prompt, @"^password:\s*$", RegexOptions.IgnoreCase)) return 2;
                Console.WriteLine(Password(ip));
                return 0;
            }
            if (args.Length == 2 && args[0] == "--has-password")
            {
                string ip = Ip(args[1], hosts);
                if (ip == null) return 1;
                return String.IsNullOrEmpty(Password(ip)) ? 1 : 0;
            }
            if (args.Length == 1 && args[0] == "--password-map")
            {
                var result = new Dictionary<string, string>();
                foreach (string ip in hosts.Values.Distinct())
                    if (File.Exists(Path.Combine(Store, "root_" + Key(ip) + ".dpapi"))) result[ip] = Password(ip);
                Console.Write(new JavaScriptSerializer().Serialize(result));
                return 0;
            }
            bool scp = name == "scp";
            string destination = Destination(args, scp, hosts);
            string real = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "System32", "OpenSSH", scp ? "scp.exe" : "ssh.exe");
            var start = new ProcessStartInfo(real, String.Join(" ", args.Select(Quote))) {
                UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
            };
            if (destination != null)
            {
                start.EnvironmentVariables["SSH_ASKPASS"] = Path.Combine(Folder, "Oakestra-AskPass.exe");
                start.EnvironmentVariables["SSH_ASKPASS_REQUIRE"] = "force";
                start.EnvironmentVariables["OAK_SSH_IP"] = destination;
            }
            using (Process child = Process.Start(start))
            {
                IntPtr job = ChildJob(child);
                Task stdout = child.StandardOutput.BaseStream.CopyToAsync(Console.OpenStandardOutput());
                Task stderr = child.StandardError.BaseStream.CopyToAsync(Console.OpenStandardError());
                var stdin = new Thread(() => {
                    try
                    {
                        Stream input = Console.OpenStandardInput();
                        Stream output = child.StandardInput.BaseStream;
                        byte[] buffer = new byte[8192];
                        int count;
                        // VS Code sends a short command, then waits with stdin
                        // still open. Flush each chunk instead of waiting for EOF.
                        while ((count = input.Read(buffer, 0, buffer.Length)) > 0)
                        {
                            output.Write(buffer, 0, count);
                            output.Flush();
                        }
                        child.StandardInput.Close();
                    }
                    catch (IOException) { }
                    catch (ObjectDisposedException) { }
                });
                stdin.IsBackground = true;
                stdin.Start();
                try { child.WaitForExit(); Task.WaitAll(stdout, stderr); return child.ExitCode; }
                finally { if (job != IntPtr.Zero) CloseHandle(job); }
            }
        }
        catch
        {
            Console.Error.WriteLine("Oakestra SSH credentials unavailable. Run Develop.ps1 and enter the password again (N).");
            return 1;
        }
    }
}
