// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"
#include "Framework/Application/IInputProcessor.h"
#include "Framework/Commands/InputChord.h"

namespace PawnWire
{
class FRecorder;
class FToolbar final : public IInputProcessor
{
    friend class FForeignClipTest;
    FRecorder& Recorder;
    enum EAction { SaveLast, StartRecord, StopRecord, Bookmark, ActionCount };
    TWeakPtr<class SShortcutField> Fields[ActionCount];
    FInputChord Shortcuts[ActionCount];
    FString Display, Previous, Notice;
    bool bClipsExpanded = false;
    double Next = 0;
    FDelegateHandle Registration, EndPlayHandle;
    void Register();
    void AddBookmark();
    TSharedRef<SWidget> Menu();
    FString Conflicts(const FInputChord& Chord, bool& bBlocked, bool* bOverlap = nullptr) const;
    TSharedRef<SWidget> ShortcutSettings();
public:
    explicit FToolbar(FRecorder& InRecorder) : Recorder(InRecorder) {}
    TFunction<void()> Begin;
    TFunction<bool()> GameFocused;
    void Start();
    void Stop();
    virtual void Tick(float, FSlateApplication&, TSharedRef<ICursor>) override;
    virtual bool HandleKeyDownEvent(FSlateApplication&, const FKeyEvent&) override;
};
}
