// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once

#include "CoreMinimal.h"
#include "Async/Future.h"
#include <atomic>

// One foreground client. A disconnect must be visible to Tick before a new owner can drive.
class FLocalPipe
{
public:
    bool Start();
    void Stop();
    bool Poll(FString& Request);
    bool Reply(const FString& Response);
    void Disconnect();
    bool Connected() const { FScopeLock Guard(&Lock); return Owner != 0 && Owner == Generation && bConnected; }
    FString Ticket;
    static inline std::atomic<int32> Workers{0};   // Threads serving a pipe, in this process.
private:
    void Service();
    bool ReadFrame(FString& Request);
    void Drop();
    mutable FCriticalSection Lock;
    TFuture<void> Worker;
    TAtomic<bool> Stopping{false};
    uint64 Owner = 0, Generation = 0;
    double Heartbeat = 0;
    FString Pending, Health;
    void* Handle = nullptr;
    bool bConnected = false;
    FString Manifest;
    TArray<uint8> Buffer;
};
