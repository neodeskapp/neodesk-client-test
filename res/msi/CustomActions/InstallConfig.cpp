// The Companion's install-time file (src/onboard/install_file.rs in the
// client): the MSI properties SERVER, KEY, API, TOKEN and GROUP as
// key=value lines with companion=Y, in neodesk-install.txt in the install
// folder. lead/receiver-app/MSI-CONTRACT.md has the contract; files written
// before the rename say receiver=Y, which the app reads too.
//
// - SetInstallConfigData (immediate) reads the properties and hands them
//   with the install folder to the deferred action as its CustomActionData:
//   the folder on the first line, then the file's lines.
// - WriteInstallConfig (deferred, as the system) writes the file. A folder
//   below Program Files is only the system's and the administrators' to
//   change, which the app checks before it takes the file.
// - RemoveInstallConfig (deferred, as the system, on removal) deletes the
//   file and what the app keeps next to it.
// - CarryInstallConfig (deferred, as the system, right after the old
//   product is removed) moves the file from the folder of an install under
//   the app's old name (NeoDesk Support Agent) into the new folder, so an
//   update that gets no properties keeps the computer's server, and removes
//   the old folder when nothing else is left in it.
#include "pch.h"

#include <string>

#include <shlwapi.h>
#include <strutil.h>

static const wchar_t* INSTALL_CONFIG_NAME = L"neodesk-install.txt";

// A property's value without line breaks and surrounding blanks; empty when
// the property is not set.
static std::wstring PropertyLine(LPCWSTR name)
{
    LPWSTR value = NULL;
    std::wstring out;
    if (SUCCEEDED(WcaGetProperty(name, &value)) && value != NULL) {
        out = value;
    }
    ReleaseStr(value);
    std::wstring clean;
    for (wchar_t c : out) {
        if (c != L'\r' && c != L'\n' && c != L'\0') {
            clean.push_back(c);
        }
    }
    const wchar_t* blanks = L" \t";
    size_t start = clean.find_first_not_of(blanks);
    if (start == std::wstring::npos) {
        return L"";
    }
    size_t end = clean.find_last_not_of(blanks);
    return clean.substr(start, end - start + 1);
}

UINT __stdcall SetInstallConfigData(__in MSIHANDLE hInstall)
{
    HRESULT hr = WcaInitialize(hInstall, "SetInstallConfigData");
    ExitOnFailure(hr, "Failed to initialize");
    {
        std::wstring folder = PropertyLine(L"INSTALLFOLDER_INNER");
        std::wstring server = PropertyLine(L"SERVER");
        if (folder.empty() || server.empty()) {
            WcaLog(LOGMSG_STANDARD, "No SERVER: no install-time file.");
            goto LExit;
        }
        std::wstring data = folder + L"\n" + L"companion=Y\n";
        const struct {
            LPCWSTR property;
            LPCWSTR key;
        } lines[] = {
            { L"SERVER", L"server" },
            { L"KEY", L"key" },
            { L"API", L"api" },
            { L"TOKEN", L"token" },
            { L"GROUP", L"group" },
        };
        for (const auto& line : lines) {
            std::wstring value = PropertyLine(line.property);
            if (!value.empty()) {
                data += std::wstring(line.key) + L"=" + value + L"\n";
            }
        }
        hr = WcaSetProperty(L"WriteInstallConfig", data.c_str());
        ExitOnFailure(hr, "Failed to hand over the install-time file");
        WcaLog(LOGMSG_STANDARD, "The install-time file will be written for %ls.", server.c_str());
    }

LExit:
    return WcaFinalize(SUCCEEDED(hr) ? ERROR_SUCCESS : ERROR_INSTALL_FAILURE);
}

UINT __stdcall WriteInstallConfig(__in MSIHANDLE hInstall)
{
    HRESULT hr = S_OK;
    LPWSTR pwzData = NULL;
    HANDLE file = INVALID_HANDLE_VALUE;

    hr = WcaInitialize(hInstall, "WriteInstallConfig");
    ExitOnFailure(hr, "Failed to initialize");

    hr = WcaGetProperty(L"CustomActionData", &pwzData);
    ExitOnFailure(hr, "failed to get CustomActionData");
    {
        std::wstring data = pwzData ? pwzData : L"";
        size_t newline = data.find(L'\n');
        if (newline == std::wstring::npos || newline == 0) {
            WcaLog(LOGMSG_STANDARD, "No install-time file to write.");
            goto LExit;
        }
        std::wstring folder = data.substr(0, newline);
        std::wstring text = data.substr(newline + 1);
        if (PathIsRootW(folder.c_str()) || !PathIsDirectoryW(folder.c_str())) {
            WcaLog(LOGMSG_STANDARD, "Refusing the install-time file in '%ls'.", folder.c_str());
            goto LExit;
        }
        if (folder.back() != L'\\') {
            folder.push_back(L'\\');
        }
        std::wstring path = folder + INSTALL_CONFIG_NAME;

        int bytes = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), (int)text.size(), NULL, 0, NULL, NULL);
        std::string utf8(bytes > 0 ? bytes : 0, '\0');
        if (bytes > 0) {
            WideCharToMultiByte(CP_UTF8, 0, text.c_str(), (int)text.size(), &utf8[0], bytes, NULL, NULL);
        }
        file = CreateFileW(path.c_str(), GENERIC_WRITE, 0, NULL, CREATE_ALWAYS,
            FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT, NULL);
        if (file == INVALID_HANDLE_VALUE) {
            hr = HRESULT_FROM_WIN32(GetLastError());
            ExitOnFailure(hr, "Failed to create the install-time file");
        }
        DWORD written = 0;
        if (!WriteFile(file, utf8.data(), (DWORD)utf8.size(), &written, NULL) || written != utf8.size()) {
            hr = HRESULT_FROM_WIN32(GetLastError());
            ExitOnFailure(hr, "Failed to write the install-time file");
        }
        WcaLog(LOGMSG_STANDARD, "Wrote the install-time file in '%ls'.", folder.c_str());
    }

LExit:
    if (file != INVALID_HANDLE_VALUE) {
        CloseHandle(file);
    }
    ReleaseStr(pwzData);
    return WcaFinalize(SUCCEEDED(hr) ? ERROR_SUCCESS : ERROR_INSTALL_FAILURE);
}

// CustomActionData: the old install folder, '|', the new install folder.
// '|' can't occur in a Windows path.
UINT __stdcall CarryInstallConfig(__in MSIHANDLE hInstall)
{
    HRESULT hr = S_OK;
    LPWSTR pwzData = NULL;

    hr = WcaInitialize(hInstall, "CarryInstallConfig");
    ExitOnFailure(hr, "Failed to initialize");

    hr = WcaGetProperty(L"CustomActionData", &pwzData);
    ExitOnFailure(hr, "failed to get CustomActionData");
    {
        std::wstring data = pwzData ? pwzData : L"";
        size_t bar = data.find(L'|');
        if (bar == std::wstring::npos) {
            goto LExit;
        }
        std::wstring from = data.substr(0, bar);
        std::wstring to = data.substr(bar + 1);
        if (from.empty() || to.empty() || PathIsRootW(from.c_str()) || PathIsRootW(to.c_str())) {
            goto LExit;
        }
        if (from.back() != L'\\') {
            from.push_back(L'\\');
        }
        if (to.back() != L'\\') {
            to.push_back(L'\\');
        }
        if (_wcsicmp(from.c_str(), to.c_str()) == 0) {
            goto LExit;
        }
        std::wstring source = from + INSTALL_CONFIG_NAME;
        std::wstring target = to + INSTALL_CONFIG_NAME;
        DWORD attributes = GetFileAttributesW(source.c_str());
        if (attributes == INVALID_FILE_ATTRIBUTES) {
            WcaLog(LOGMSG_STANDARD, "No install-time file in '%ls'.", from.c_str());
            goto LExit;
        }
        if (attributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) {
            WcaLog(LOGMSG_STANDARD, "Leaving '%ls': not a plain file.", source.c_str());
            goto LExit;
        }
        if (GetFileAttributesW(target.c_str()) != INVALID_FILE_ATTRIBUTES) {
            WcaLog(LOGMSG_STANDARD, "'%ls' has an install-time file already.", to.c_str());
            goto LExit;
        }
        // The new folder is made below Program Files by the system, so it
        // takes Program Files' permissions, which the app checks.
        if (!CreateDirectoryW(to.c_str(), NULL) && GetLastError() != ERROR_ALREADY_EXISTS) {
            WcaLog(LOGMSG_STANDARD, "Can't make '%ls': %u.", to.c_str(), GetLastError());
            goto LExit;
        }
        if (!CopyFileW(source.c_str(), target.c_str(), TRUE)) {
            WcaLog(LOGMSG_STANDARD, "Can't copy '%ls' to '%ls': %u.", source.c_str(), target.c_str(), GetLastError());
            goto LExit;
        }
        DeleteFileW(source.c_str());
        WcaLog(LOGMSG_STANDARD, "Moved the install-time file from '%ls' to '%ls'.", from.c_str(), to.c_str());
        // The old product's removal took its own files; an empty folder goes.
        if (RemoveDirectoryW(from.c_str())) {
            WcaLog(LOGMSG_STANDARD, "Removed the old folder '%ls'.", from.c_str());
        }
    }

LExit:
    ReleaseStr(pwzData);
    // Never fails the install: without the file the app asks for its server.
    return WcaFinalize(ERROR_SUCCESS);
}

UINT __stdcall RemoveInstallConfig(__in MSIHANDLE hInstall)
{
    HRESULT hr = S_OK;
    LPWSTR pwzData = NULL;

    hr = WcaInitialize(hInstall, "RemoveInstallConfig");
    ExitOnFailure(hr, "Failed to initialize");

    hr = WcaGetProperty(L"CustomActionData", &pwzData);
    ExitOnFailure(hr, "failed to get CustomActionData");
    {
        std::wstring folder = pwzData ? pwzData : L"";
        if (folder.empty() || PathIsRootW(folder.c_str())) {
            goto LExit;
        }
        if (folder.back() != L'\\') {
            folder.push_back(L'\\');
        }
        const wchar_t* names[] = {
            L"neodesk-install.txt",
            L"neodesk-install.txt.new",
            L"uninstall-shortcut.lnk.blocked",
        };
        for (const wchar_t* name : names) {
            std::wstring path = folder + name;
            if (DeleteFileW(path.c_str())) {
                WcaLog(LOGMSG_STANDARD, "Removed '%ls'.", path.c_str());
            }
        }
    }

LExit:
    ReleaseStr(pwzData);
    return WcaFinalize(SUCCEEDED(hr) ? ERROR_SUCCESS : ERROR_INSTALL_FAILURE);
}
