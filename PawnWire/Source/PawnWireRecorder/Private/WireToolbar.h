// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"
#include "WireClip.h"
#include "Async/Future.h"
#include "Widgets/Layout/SBox.h"
#include "Widgets/Input/SComboButton.h"
#include "Widgets/Text/STextBlock.h"
#include "Framework/Application/IInputProcessor.h"
#include "Framework/Commands/InputChord.h"

namespace PawnWire
{
class FRecorder;
class FToolbar final : public IInputProcessor
{
    friend class FForeignClipTest;
    friend class FClipPanelTest;
    void Refresh(double Now);
    FRecorder& Recorder;
    enum EAction { SaveLast, StartRecord, StopRecord, Bookmark, ActionCount };
    TWeakPtr<class SShortcutField> Fields[ActionCount];
    FInputChord Shortcuts[ActionCount];
    FString Display, Previous, Notice, Stats, Detail, Compact;
    bool ShowStats=false, SavedProfile=false, NearLimit=false;
    uint64 LastAlert=0;
    double PressureSince=0;
    FSlateColor Health=FSlateColor::UseForeground();
    TWeakPtr<SComboButton> CustomButton;
    TWeakPtr<SBox> ClipBody, Confirmation;
    uint64 ScanRevision=0;
    void Confirm(const TSharedRef<SBox>& Box,const FString& Message,TFunction<void()> Apply);
    TFuture<TArray<FReceipt>> Scan;
    void RequestClips();
    void FinishScan();
    // The interrupted recordings. What may be done with each is decided by the recorder's review state.
    TWeakPtr<SBox> InterruptedBody;
    uint32 SeenChanges=0,SeenActions=0;
    bool bInterruptedExpanded=false;
    FString Interrupted() const;    // The badge. Empty while there is none.
    void ShowInterrupted();
    TSharedRef<SWidget> ClipControls();
    FString StatsLine;
    TSharedRef<SWidget> CustomSettings();
    void SetDuration(const FString& Value);

    bool bClipsExpanded = false;
    double Next = 0;
    FDelegateHandle Registration, StartPlayHandle, EndPlayHandle, EndedPlayHandle;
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
