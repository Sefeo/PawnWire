// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "LocalPipe.h"
#include "Async/Async.h"
#include "HAL/FileManager.h"
#include "Misc/FileHelper.h"
#include "Interfaces/IPluginManager.h"
#include "Misc/Paths.h"
#include "Serialization/JsonSerializer.h"
#include "WireVersions.h"
#include "Windows/WindowsHWrapper.h"
#include "Windows/AllowWindowsPlatformTypes.h"
#include <sddl.h>
#include "Windows/HideWindowsPlatformTypes.h"

namespace
{
    constexpr uint32 Limit = 65536;

    // Restrict this instance to the logon session that launched Unreal.
    PSECURITY_DESCRIPTOR MakeDescriptor()
    {
        HANDLE Token = nullptr;
        if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &Token)) return nullptr;
        DWORD Bytes = 0;
        GetTokenInformation(Token, TokenLogonSid, nullptr, 0, &Bytes);
        TArray<uint8> Storage;
        Storage.SetNumUninitialized(Bytes);
        const bool Ok = GetTokenInformation(Token, TokenLogonSid, Storage.GetData(), Bytes, &Bytes) != 0;
        CloseHandle(Token);
        if (!Ok) return nullptr;

        const TOKEN_GROUPS* Groups = reinterpret_cast<TOKEN_GROUPS*>(Storage.GetData());
        LPWSTR Sid = nullptr;
        if (!Groups->GroupCount || !ConvertSidToStringSidW(Groups->Groups[0].Sid, &Sid)) return nullptr;
        const FString Rules = FString::Printf(TEXT("D:P(A;;GRGW;;;%s)"), Sid);
        LocalFree(Sid);
        PSECURITY_DESCRIPTOR Descriptor = nullptr;
        ConvertStringSecurityDescriptorToSecurityDescriptorW(*Rules, SDDL_REVISION_1, &Descriptor, nullptr);
        return Descriptor;
    }
}

bool FLocalPipe::Start()
{
    const FString Root = FPlatformMisc::GetEnvironmentVariable(TEXT("LOCALAPPDATA"));
    if (Root.IsEmpty()) return false;
    const FString Dir = Root / TEXT("PawnWire/Sessions");
    if (!IFileManager::Get().MakeDirectory(*Dir, true)) return false;

    PSECURITY_DESCRIPTOR Acl = MakeDescriptor();
    if (!Acl) return false;
    SECURITY_ATTRIBUTES Attr = {sizeof(SECURITY_ATTRIBUTES), Acl, false};
    Ticket = FGuid::NewGuid().ToString(EGuidFormats::Digits);
    const FString Id = FGuid::NewGuid().ToString(EGuidFormats::Digits);
    const FString Name = TEXT("\\\\.\\pipe\\PawnWire-") + Id;
    HANDLE Pipe = CreateNamedPipeW(*Name, PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE,
        PIPE_TYPE_BYTE | PIPE_NOWAIT | PIPE_REJECT_REMOTE_CLIENTS,
        1, Limit + 4, Limit + 4, 0, &Attr);
    LocalFree(Acl);
    if (Pipe == INVALID_HANDLE_VALUE) return false;
    Handle = Pipe;
    const uint32 Pid = FPlatformProcess::GetCurrentProcessId();
    Manifest = Dir / FString::Printf(TEXT("%u.json"), Pid);
    // The CLI compares the protocol before it connects. The plugin's folder leads it to the CLI that fits.
    const auto Entry = MakeShared<FJsonObject>();
    Entry->SetNumberField(TEXT("pid"), Pid);
    Entry->SetStringField(TEXT("id"), Id);
    Entry->SetStringField(TEXT("ticket"), Ticket);
    Entry->SetNumberField(TEXT("protocol"), PawnWire::Protocol);
    Entry->SetStringField(TEXT("version"), PawnWire::PluginVersion());
    if (const auto Plugin = IPluginManager::Get().FindPlugin(TEXT("PawnWire")))
        Entry->SetStringField(TEXT("plugin"), FPaths::ConvertRelativePathToFull(Plugin->GetBaseDir()));
    FString Json;
    FJsonSerializer::Serialize(Entry, TJsonWriterFactory<>::Create(&Json));
    if (FFileHelper::SaveStringToFile(Json, *Manifest, FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM))
    {
        Health = Dir / (Id + TEXT(".health"));
        Heartbeat = FPlatformTime::Seconds();
        ++Workers;
        Worker = Async(EAsyncExecution::Thread, [this]() { Service(); --Workers; });
        return true;
    }
    Stop();
    return false;
}

void FLocalPipe::Disconnect()
{
    FScopeLock Guard(&Lock);
    if (Owner && Owner == Generation) Drop();
    Owner = 0;
}

void FLocalPipe::Drop()
{
    Pending.Reset();
    if (Handle) DisconnectNamedPipe(Handle);
    Buffer.Reset();
    bConnected = false;
}

void FLocalPipe::Stop()
{
    if (!Handle) return;
    Stopping.Store(true);
    if (Worker.IsValid()) Worker.Wait();
    if (!Health.IsEmpty()) IFileManager::Get().Delete(*Health);
    Drop();
    CloseHandle(Handle);
    Handle = nullptr;
    IFileManager::Get().Delete(*Manifest);
}

bool FLocalPipe::Poll(FString& Request)
{
    FScopeLock Guard(&Lock);
    Heartbeat = FPlatformTime::Seconds();
    if (Owner && (!bConnected || Owner != Generation))
    {
        Owner = 0;
        return false;
    }
    if (!bConnected) return false;
    Owner = Generation;
    if (Pending.IsEmpty()) return false;
    Request = MoveTemp(Pending);
    Pending.Reset();
    return true;
}

void FLocalPipe::Service()
{
    double NextReport = 0, LastActivity = 0;
    while (!Stopping.Load())
    {
        const double Now = FPlatformTime::Seconds();
        double TickTime;
        {
            FScopeLock Guard(&Lock);
            TickTime = Heartbeat;
            const bool WasConnected = bConnected;
            FString Frame;
            if (ReadFrame(Frame))
            {
                if (!Pending.IsEmpty()) Drop();
                else Pending = MoveTemp(Frame);
                LastActivity = Now;
            }
            if (!WasConnected && bConnected) LastActivity = Now;
            // Abandon clients that never finish sending a frame even if Tick is stalled.
            if (bConnected && Owner != Generation && Now - LastActivity > 8.) Drop();
        }
        if (Now >= NextReport)
        {
            const FString Report = FString::Printf(TEXT("%lld"), FDateTime::UtcNow().GetTicks()
                - int64((Now - TickTime) * ETimespan::TicksPerSecond));
            FFileHelper::SaveStringToFile(Report, *Health, FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM);
            NextReport = Now + 1.;
        }
        FPlatformProcess::SleepNoStats(.005f);
    }
}

bool FLocalPipe::ReadFrame(FString& Request)
{
    if (!bConnected)
    {
        if (!ConnectNamedPipe(Handle, nullptr))
        {
            const DWORD Error = GetLastError();
            if (Error != ERROR_PIPE_CONNECTED)
            {
                if (Error != ERROR_PIPE_LISTENING) Drop();
                return false;
            }
        }
        ++Generation;
        bConnected = true;
    }
    DWORD Available = 0;
    if (!PeekNamedPipe(Handle, nullptr, 0, nullptr, &Available, nullptr))
    {
        Drop();
        return false;
    }
    if (Available)
    {
        const int32 Offset = Buffer.Num();
        const DWORD Want = FMath::Min<DWORD>(Available, Limit + 4 - Offset);
        Buffer.AddUninitialized(Want);
        DWORD Read = 0;
        if (!ReadFile(Handle, Buffer.GetData() + Offset, Want, &Read, nullptr))
        {
            Drop();
            return false;
        }
        Buffer.SetNum(Offset + Read, EAllowShrinking::No);
    }
    if (Buffer.Num() < 4) return false;
    uint32 Length = 0;
    FMemory::Memcpy(&Length, Buffer.GetData(), 4);
    if (!Length || Length > Limit) { Drop(); return false; }
    if (Buffer.Num() < int32(Length + 4)) return false;
    FUTF8ToTCHAR Decoded(reinterpret_cast<const ANSICHAR*>(Buffer.GetData() + 4), Length);
    Request = FString(Decoded.Length(), Decoded.Get());
    Buffer.RemoveAt(0, Length + 4, EAllowShrinking::No);
    return true;
}

bool FLocalPipe::Reply(const FString& Response)
{
    FScopeLock Guard(&Lock);
    if (!bConnected || !Owner || Owner != Generation) return false;
    FTCHARToUTF8 Utf8(*Response);
    const uint32 Length = Utf8.Length();
    if (Length > Limit) { Drop(); return false; }
    TArray<uint8> Frame;
    Frame.Append(reinterpret_cast<const uint8*>(&Length), 4);
    Frame.Append(reinterpret_cast<const uint8*>(Utf8.Get()), Length);
    DWORD Written = 0;
    if (WriteFile(Handle, Frame.GetData(), Frame.Num(), &Written, nullptr) && Written == uint32(Frame.Num())) return true;
    Drop();
    return false;
}
