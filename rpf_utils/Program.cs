using CodeWalker.GameFiles;
using System;
using System.Collections.Generic;
using System.IO;

namespace RpfUtilsLib
{
    public static class RpfUtils
    {
        public static bool ContainsDirectory(string rpfPath, string innerPath, string gtaFolder, bool isGen9)
        {
            GTA5Keys.LoadFromPath(gtaFolder, isGen9, null);
            try
            {
                ReadDirectory(rpfPath, innerPath, null);
                return true;
            }
            catch (DirectoryNotFoundException)
            {
                return false;
            }
        }

        public static string[] ImportFilesToRpf(
            string rpfPath,
            string innerPath,
            string gtaFolder,
            bool isGen9,
            string[] filesToImport)
        {
            var logs = new List<string>();

            GTA5Keys.LoadFromPath(gtaFolder, isGen9, null);
            var directory = ReadDirectory(rpfPath, innerPath, logs);
            for (var archive = directory.File; archive != null; archive = archive.Parent)
            {
                archive.Encryption = RpfEncryption.OPEN;
            }

            foreach (var path in filesToImport)
            {
                var source = new FileInfo(path);
                if (source.Length > 0x3FFFFFFF)
                {
                    throw new InvalidDataException($"File too large: {path}");
                }

                var data = File.ReadAllBytes(path);
                var newFile = source.Extension.Equals(".bik", StringComparison.OrdinalIgnoreCase)
                    ? CreateUncompressedBinkFile(directory, source.Name, data)
                    : RpfFile.CreateFile(directory, source.Name, data);
                logs.Add($"Imported {newFile} to {directory}");
            }

            var written = ReadDirectory(rpfPath, innerPath, null);
            long archiveLength = new FileInfo(rpfPath).Length;
            foreach (var path in filesToImport)
            {
                string name = Path.GetFileName(path);
                var entry = written.Files.Find(file => file.Name.Equals(name, StringComparison.OrdinalIgnoreCase));
                if (entry == null)
                {
                    throw new InvalidDataException($"Imported entry is missing after reopening {rpfPath}: {name}");
                }

                long offset = (long)entry.FileOffset * 512;
                long available = Math.Min(entry.File.FileSize, archiveLength - entry.File.StartPos);
                if (offset > available || entry.GetFileSize() > available - offset)
                {
                    throw new InvalidDataException($"Imported entry extends outside {rpfPath}: {name}");
                }
                if (name.EndsWith(".bik", StringComparison.OrdinalIgnoreCase) &&
                    !IsUncompressedBink(entry, new FileInfo(path).Length))
                {
                    throw new InvalidDataException($"Imported Bink entry has invalid fields in {rpfPath}: {name}");
                }
            }

            return logs.ToArray();
        }

        private static RpfDirectoryEntry ReadDirectory(string rpfPath, string innerPath, List<string> logs)
        {
            var archive = new RpfFile(rpfPath, "");
            archive.ScanStructure(null, error => logs?.Add($"[Warning] {error}"));
            if (archive.Root == null || archive.LastException != null)
            {
                throw new InvalidDataException($"Could not read RPF archive: {rpfPath}", archive.LastException);
            }

            var directory = archive.Root;
            var parts = innerPath.Split(new[] { '\\', '/' }, StringSplitOptions.RemoveEmptyEntries);
            foreach (var part in parts)
            {
                var next = directory.Directories.Find(entry => entry.Name.Equals(part, StringComparison.OrdinalIgnoreCase));
                if (next == null && part.EndsWith(".rpf", StringComparison.OrdinalIgnoreCase))
                {
                    var file = directory.Files.Find(entry => entry.Name.Equals(part, StringComparison.OrdinalIgnoreCase));
                    var nested = file == null ? null : directory.File.FindChildArchive(file);
                    if (nested?.LastException != null)
                    {
                        throw new InvalidDataException($"Could not read nested RPF archive: {nested.Path}", nested.LastException);
                    }
                    next = nested?.Root;
                }
                if (next == null)
                {
                    throw new DirectoryNotFoundException($"RPF directory '{innerPath}' was not found at '{part}' in {rpfPath}");
                }
                directory = next;
            }
            return directory;
        }

        private static bool IsUncompressedBink(RpfFileEntry entry, long size)
        {
            var binary = entry as RpfBinaryFileEntry;
            return binary != null && binary.FileSize == 0 &&
                binary.FileUncompressedSize == size && binary.EncryptionType == 0;
        }

        private static RpfFileEntry CreateUncompressedBinkFile(RpfDirectoryEntry directory, string name, byte[] data)
        {
            var previous = directory.Files.Find(file => file.Name.Equals(name, StringComparison.OrdinalIgnoreCase));

            // CodeWalker stores .awc entries verbatim. Write the payload first,
            // then publish the final .bik name and replace the old entry in one header write.
            string temporaryName = Guid.NewGuid().ToString("N") + ".awc";
            var staged = RpfFile.CreateFile(directory, temporaryName, data, overwrite: false);
            if (!IsUncompressedBink(staged, data.Length))
            {
                RpfFile.DeleteEntry(staged);
                throw new InvalidDataException($"CodeWalker did not store {name} as an uncompressed binary file.");
            }

            if (previous != null)
            {
                directory.Files.Remove(previous);
            }
            RpfFile.RenameEntry(staged, name);
            return staged;
        }
    }
}
