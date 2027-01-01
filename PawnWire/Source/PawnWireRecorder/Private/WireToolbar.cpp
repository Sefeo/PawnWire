// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireToolbar.h"
#include "Async/Async.h"
#include "WireInspection.h"
#include "WireJson.h"
#include "GameFramework/InputSettings.h"
#include "Widgets/Images/SImage.h"
#include "Styling/AppStyle.h"
#include "Styling/StyleColors.h"
#include "Widgets/Input/SCheckBox.h"
#include "Misc/MessageDialog.h"
#include "Widgets/Layout/SBorder.h"
#include "WireRecorder.h"
#include "WireRecovery.h"
#include "WireHistory.h"
#if PW_TEST_HOST
#include "WireJournal.h"
#include "GameFramework/Character.h"
#include "GameFramework/PlayerController.h"
#include "TestBlocker.h"
#endif
#include "ToolMenus.h"
#include "Framework/Commands/InputBindingManager.h"
#include "Framework/Commands/UICommandInfo.h"
#include "Framework/Notifications/NotificationManager.h"
#include "Widgets/Notifications/SNotificationList.h"
#include "Widgets/Input/SButton.h"
#include "Widgets/Input/SComboButton.h"
#include "Widgets/Input/SEditableTextBox.h"
#include "Widgets/Layout/SScrollBox.h"
#include "Widgets/Layout/SBox.h"
#include "Widgets/Layout/SExpandableArea.h"
#if WITH_DEV_AUTOMATION_TESTS
#include "Misc/AutomationTest.h"
#include "Algo/StableSort.h"
#include "HAL/PlatformFileManager.h"
#include <limits>
#include "Misc/FileHelper.h"
#include "HAL/FileManager.h"
#include "Misc/ScopeExit.h"
#endif
#include "Widgets/Text/STextBlock.h"
#include "HAL/PlatformApplicationMisc.h"
#include "Misc/ConfigCacheIni.h"
#include "Editor.h"
#include "Engine/World.h"

namespace PawnWire
{
static FText Label(const FString& Text) { return FText::FromString(Text); }

static const TCHAR* const ShortcutNames[] = { TEXT("Shortcut"), TEXT("StartRecording"), TEXT("StopRecording"), TEXT("Bookmark") };

static FInputChord KeyboardChord(const FKeyEvent& Event)
{
    return FInputChord(Event.GetKey(), Event.IsShiftDown(), Event.IsControlDown(), Event.IsAltDown(), Event.IsCommandDown());
}

// Keep the original key name setting readable by older installations.
static void StoreShortcut(const TCHAR* Name, const FInputChord& Chord)
{
    GConfig->SetString(TEXT("PawnWire"), Name, *Chord.Key.ToString(), GEditorPerProjectIni);
    const int32 Mask = Chord.bShift | (Chord.bCtrl << 1) | (Chord.bAlt << 2) | (Chord.bCmd << 3);
    GConfig->SetInt(TEXT("PawnWire"), *(FString(Name) + TEXT("Modifiers")), Mask, GEditorPerProjectIni);
}

static FInputChord LoadShortcut(const TCHAR* Name, FKey DefaultKey)
{
    FString Value;
    int32 Mask = 0;
    if (!GConfig->GetString(TEXT("PawnWire"), Name, Value, GEditorPerProjectIni)) return FInputChord(DefaultKey);
    GConfig->GetInt(TEXT("PawnWire"), *(FString(Name) + TEXT("Modifiers")), Mask, GEditorPerProjectIni);
    FKey Key{FName(*Value)};
    if (!Key.IsValid() || Key.IsModifierKey()) return {};
    return FInputChord(Key, Mask & 1, Mask & 2, Mask & 4, Mask & 8);
}

void FRecorder::LoadPreferences()
{
    FString Value;
    GConfig->GetBool(TEXT("PawnWire"),TEXT("CaptureKeys"),bKeys,GEditorPerProjectIni);
    if (GConfig->GetString(TEXT("PawnWire"),TEXT("HistorySeconds"),Value,GEditorPerProjectIni))
    {
        const int32 N=FCString::Atoi(*Value);
        if (N>0 && N<=600 && FString::FromInt(N)==Value) SetSeconds(N);
        else Warn(TEXT("Invalid duration. Using 30 seconds."));
    }
    int32 Version=0;
    if (GConfig->GetInt(TEXT("PawnWire.Custom"),TEXT("Version"),Version,GEditorPerProjectIni) && Version==1)
    {
        FHistoryProfile Loaded;
        for (const auto& O:HistoryOptions)
            if (!GConfig->GetString(TEXT("PawnWire.Custom"),O.Track,Loaded.Values.FindChecked(O.Track),GEditorPerProjectIni))
                Loaded.Values.Remove(O.Track);
        if (Loaded.Valid()) {Profile=Loaded;HasStoredProfile=true;}
    }
    if (FParse::Value(FCommandLine::Get(),TEXT("PawnWireHistory="),Value)) return;
    if (!GConfig->GetString(TEXT("PawnWire"),TEXT("History"),Value,GEditorPerProjectIni)) return;
    if (Value==TEXT("Custom") && !HasStoredProfile) Warn(TEXT("Invalid Custom settings. History is off."));
    else if (Value==TEXT("Custom")) SetMode(EHistory::Custom);
    else if (Value==TEXT("Lite")) SetMode(EHistory::Lite);
    else if (Value==TEXT("Full")) SetMode(EHistory::Full);
}

void FToolbar::Start()
{
    StartPlayHandle=FEditorDelegates::PreBeginPIE.AddLambda([this](bool){ Recorder.ReportPlay(EPlayEvent::Starting); });
    EndPlayHandle=FEditorDelegates::EndPIE.AddLambda([this](bool){
        Recorder.ResetReportSession();
        Recorder.ReportPlay(EPlayEvent::Ending);
    });
    EndedPlayHandle=FEditorDelegates::ShutdownPIE.AddLambda([this](bool){ Recorder.ReportPlay(EPlayEvent::Ended); });
    for (int32 I=0; I<ActionCount; ++I)
        Shortcuts[I] = LoadShortcut(ShortcutNames[I], I == SaveLast ? EKeys::F9 : EKeys::Invalid);
    if (!FParse::Param(FCommandLine::Get(),TEXT("PawnWireTestHost")))
    {
        GConfig->GetBool(TEXT("PawnWire"),TEXT("ShowStats"),ShowStats,GEditorPerProjectIni);
        SavedProfile=Recorder.HasStoredProfile;
    }
    Registration = UToolMenus::RegisterStartupCallback(FSimpleMulticastDelegate::FDelegate::CreateRaw(this,&FToolbar::Register));
}

void FToolbar::Stop()
{
    if (Scan.IsValid()) Scan.Wait();
    FEditorDelegates::PreBeginPIE.Remove(StartPlayHandle);
    FEditorDelegates::EndPIE.Remove(EndPlayHandle);
    FEditorDelegates::ShutdownPIE.Remove(EndedPlayHandle);
    UToolMenus::UnRegisterStartupCallback(Registration);
    if (UObjectInitialized()) UToolMenus::UnregisterOwner(this);
    Begin=nullptr;
    GameFocused=nullptr;
}

FString FToolbar::Conflicts(const FInputChord& Chord, bool& bBlocked, bool* bOverlap) const
{
    bBlocked = false;
    if (bOverlap) *bOverlap = false;
    if (!Chord.IsValidChord()) return {};
    TArray<FString> Lines;
    if (Recorder.Mapped) Recorder.Mapped(Chord.Key, Lines);
    const auto* Settings = GetDefault<UInputSettings>();
    for (const auto& Action : Settings->GetActionMappings())
        if (Action.Key == Chord.Key && (!Action.bShift || Chord.bShift) && (!Action.bCtrl || Chord.bCtrl) &&
            (!Action.bAlt || Chord.bAlt) && (!Action.bCmd || Chord.bCmd))
            Lines.AddUnique(TEXT("Legacy action: ") + Action.ActionName.ToString());
    for (const auto& Axis : Settings->GetAxisMappings())
        if (Axis.Key == Chord.Key) Lines.AddUnique(TEXT("Legacy axis: ") + Axis.AxisName.ToString());
    bBlocked = !Lines.IsEmpty();
    TArray<TSharedPtr<FBindingContext>> Contexts;
    auto& Manager = FInputBindingManager::Get();
    Manager.GetKnownInputContexts(Contexts);
    for (const auto& C : Contexts)
    {
        auto Command=Manager.GetCommandInfoFromInputChord(C->GetContextName(),Chord,false);
        if(!Command) continue;
        // Evaluate bindings for gameplay even when the picker owns focus.
        // HandleKeyDownEvent requires actual viewport focus before using these exceptions.
        Lines.AddUnique(C->GetContextDesc().ToString() + TEXT(": ") + Command->GetLabel().ToString() +
            TEXT(" (") + Command->GetCommandName().ToString() + TEXT(")"));
        if(Chord==FInputChord(EKeys::F9) &&
            (Command->GetCommandName()==TEXT("ToggleBreakpoint") || Command->GetCommandName()==TEXT("ScreenCapture") ||
             Command->GetCommandName()==TEXT("ToggleEarlyExitInstruction") || Command->GetCommandName()==TEXT("TogglePreviewHere") ||
             Command->GetCommandName()==TEXT("EnableOnEnterStateBreakpoint") || Command->GetCommandName()==TEXT("ToggleFilter_ControlRigControls"))) continue;
        bBlocked = true;
    }
    if (bOverlap) *bOverlap = !Lines.IsEmpty();
    if (!Lines.IsEmpty()) Lines.Insert(bBlocked ? TEXT("PawnWire yields to these bindings:") :
        TEXT("Also bound outside gameplay. Available in the PIE viewport:"), 0);
    if (Chord.bShift || Chord.bCtrl || Chord.bAlt || Chord.bCmd)
        Lines.Add(TEXT("Modifiers can trigger game actions like sprint before the final key arrives."));
    return FString::Join(Lines, TEXT("\n"));
}

// Only listen while this field has focus.
class SShortcutField final : public SBorder
{
    bool bListening = false;
    TFunction<void(FInputChord)> Update;
public:
    SLATE_BEGIN_ARGS(SShortcutField) {}
    SLATE_END_ARGS()

    void Construct(const FArguments&, TFunction<FInputChord()> Read, TFunction<void(FInputChord)> Write)
    {
        Update = MoveTemp(Write);
        SBorder::Construct(SBorder::FArguments().Padding(0)[
            SNew(SButton).HAlign(HAlign_Center)
            .Text_Lambda([this, Read]{
                if (bListening) return Label(TEXT("Press shortcut..."));
                const auto Chord = Read();
                return Chord.IsValidChord() ? Chord.GetInputText(false) : Label(TEXT("Unbound"));
            })
            .OnClicked_Lambda([this]{ return Listen(); })]);
    }
    FReply Listen()
    {
        bListening = true;
        return FReply::Handled().SetUserFocus(AsShared());
    }
    bool IsListening() const { return bListening && HasKeyboardFocus(); }
    bool SupportsKeyboardFocus() const override { return true; }
    void OnFocusLost(const FFocusEvent& Event) override
    {
        bListening = false;
        SBorder::OnFocusLost(Event);
    }
    FReply OnPreviewKeyDown(const FGeometry&, const FKeyEvent& Event) override
    {
        if (!bListening) return FReply::Unhandled();
        const auto Chord = KeyboardChord(Event);
        if (Event.IsRepeat() || !Chord.IsValidChord() || Chord.Key.IsGamepadKey()) return FReply::Handled();
        bListening = false;
        if (Chord.Key != EKeys::Escape) Update(Chord);
        return FReply::Handled();
    }
};

static void NotifyRecorder(const FString& Text)
{
    FNotificationInfo Info(Label(TEXT("PawnWire  ") + Text));
    Info.bAllowThrottleWhenFrameRateIsLow = false;
    Info.bFireAndForget = true;
    Info.ExpireDuration = 3;
    FSlateNotificationManager::Get().AddNotification(Info);
}

void FToolbar::AddBookmark()
{
    // Each press gets its own acknowledgement, independent of pending save receipts.
    if (!Recorder.Bookmark())
        NotifyRecorder(TEXT("Bookmark failed. No active capture or marker capacity."));
    else if (Recorder.Recording())
        NotifyRecorder(TEXT("Bookmark added to recording"));
    else
        NotifyRecorder(TEXT("Bookmark added to history. Save history to keep it."));
}

bool FToolbar::HandleKeyDownEvent(FSlateApplication&, const FKeyEvent& K)
{
    if (K.IsRepeat() || !GEditor || !GEditor->PlayWorld) return false;
    const FInputChord Chord = KeyboardChord(K);
    if (!Chord.IsValidChord()) return false;
    const bool bSave = Chord == Shortcuts[SaveLast];
    const bool bBookmark = Chord == Shortcuts[Bookmark];
    if (bSave && !Recorder.CanSave() && Recorder.Pending<4) return false;
    if (bBookmark && !Recorder.Enabled()) return false;
    if (!bSave && !bBookmark && Chord != Shortcuts[Recorder.Recording() ? StopRecord : StartRecord]) return false;
    for (const auto& Weak : Fields)
        if (auto Field = Weak.Pin(); Field && Field->IsListening()) return false;

    // Manual recording can start with history off, just like the toolbar button.
    if (!bSave && !bBookmark && !Recorder.InPlay() && Begin) Begin();
    if (!Recorder.InPlay() || !GameFocused || !GameFocused()) return false;
    bool bBlocked;
    const FString Warning = Conflicts(Chord, bBlocked);
    if (bBlocked)
    {
        if (bBookmark) NotifyRecorder(TEXT("Bookmark blocked. ") + Warning);
        return false;
    }
    if (bSave) Recorder.Save();
    else if (bBookmark) AddBookmark();
    else Recorder.Toggle();
    return true;
}

TSharedRef<SWidget> FToolbar::ShortcutSettings()
{
    struct FDraft
    {
        FInputChord Keys[ActionCount];
        FString Warnings[ActionCount];
        bool Overlap[ActionCount]{};
        int32 Rejected = INDEX_NONE;
        bool Duplicate() const
        {
            for (int32 I = 0; I < ActionCount; ++I)
                for (int32 J = I + 1; J < ActionCount; ++J)
                    if (!(I == StartRecord && J == StopRecord) && Keys[I].IsValidChord() && Keys[I] == Keys[J])
                        return true;
            return false;
        }
        bool Toggle() const { return Keys[StartRecord].IsValidChord() && Keys[StartRecord] == Keys[StopRecord]; }
    };
    auto Draft = MakeShared<FDraft>();
    auto Refresh = [this, Draft](int32 I){
        Draft->Keys[I] = Shortcuts[I];
        bool bBlocked;
        Draft->Warnings[I] = Conflicts(Shortcuts[I], bBlocked, &Draft->Overlap[I]);
    };
    auto Rows = SNew(SVerticalBox);
    const TCHAR* Titles[] = { TEXT("Save history"), TEXT("Start recording"), TEXT("Stop recording"), TEXT("Bookmark") };
    for (int32 Index = 0; Index < ActionCount; ++Index)
    {
        Refresh(Index);
        auto Set = [this, Draft, Index, Refresh](FInputChord Chord){
            Draft->Keys[Index] = Chord;
            if (Draft->Duplicate())
            {
                Draft->Rejected = Index;
                Draft->Keys[Index] = Shortcuts[Index];
                return;
            }
            Draft->Rejected = INDEX_NONE;
            Shortcuts[Index] = Chord;
            StoreShortcut(ShortcutNames[Index], Chord);
            GConfig->Flush(false, GEditorPerProjectIni);
            Refresh(Index);
        };
        auto Field = SNew(SShortcutField, [Draft, Index]{ return Draft->Keys[Index]; }, Set);
        Fields[Index] = Field;
        Rows->AddSlot().AutoHeight().Padding(0,2)[SNew(SHorizontalBox)
            + SHorizontalBox::Slot().AutoWidth().VAlign(VAlign_Center)[SNew(SBox).WidthOverride(130)[
                SNew(STextBlock).Text_Lambda([Draft, Index, Title=Titles[Index]]{
                    if (Draft->Toggle() && Index == StartRecord) return Label(TEXT("Start (Toggle)"));
                    if (Draft->Toggle() && Index == StopRecord) return Label(TEXT("Stop (Toggle)"));
                    return Label(Title);
                })]]
            + SHorizontalBox::Slot().FillWidth(1)[Field]
            + SHorizontalBox::Slot().AutoWidth().VAlign(VAlign_Center)[SNew(SBox).WidthOverride(26).HAlign(HAlign_Center)[
                SNew(SImage).Image(FAppStyle::GetBrush("Icons.Warning")).ColorAndOpacity_Lambda([Draft, Index]{
                    return FSlateColor(Draft->Rejected == Index || Draft->Overlap[Index] ?
                        FLinearColor(1,.06f,.04f) : FLinearColor(1,.75f,.04f));})
                .Visibility_Lambda([Draft, Index]{return Draft->Rejected != Index && Draft->Warnings[Index].IsEmpty() ? EVisibility::Hidden : EVisibility::Visible;})
                .ToolTipText_Lambda([Draft, Index]{return Label(Draft->Rejected == Index ? TEXT("Shortcut already used. Previous binding kept.") : Draft->Warnings[Index]);})]]
            + SHorizontalBox::Slot().AutoWidth()[SNew(SButton).Text(Label(TEXT("Change")))
                .OnClicked_Lambda([Field]{return Field->Listen();})]
            + SHorizontalBox::Slot().AutoWidth().Padding(4,0)[SNew(SButton).Text(Label(TEXT("Clear")))
                .OnClicked_Lambda([Set]{Set(FInputChord()); return FReply::Handled();})]];
    }
    Rows->AddSlot().AutoHeight().Padding(0,4)[SNew(SHorizontalBox)
        + SHorizontalBox::Slot().FillWidth(1).VAlign(VAlign_Center)[SNew(STextBlock)
            .Text_Lambda([Draft]{return Label(Draft->Rejected != INDEX_NONE ?
                TEXT("Already used. Kept previous binding.\nOnly Start and Stop can share a shortcut.") :
                TEXT("Changes save automatically. Esc cancels capture.\nMatch Start and Stop to toggle."));})]
        + SHorizontalBox::Slot().AutoWidth().Padding(4,0)[SNew(SButton).Text(Label(TEXT("Reset defaults")))
            .OnClicked_Lambda([this, Draft, Refresh]{
                if (FMessageDialog::Open(EAppMsgType::YesNo, EAppReturnType::No,
                    Label(TEXT("Restore F9 for Save history and clear Start, Stop and Bookmark?"))) != EAppReturnType::Yes)
                    return FReply::Handled();
                Draft->Rejected = INDEX_NONE;
                for (int32 I=0; I<ActionCount; ++I)
                {
                    Shortcuts[I] = FInputChord(I == SaveLast ? EKeys::F9 : EKeys::Invalid);
                    StoreShortcut(ShortcutNames[I], Shortcuts[I]);
                    Refresh(I);
                }
                GConfig->Flush(false, GEditorPerProjectIni);
                return FReply::Handled();
            })]];
    return Rows;
}

void FToolbar::Tick(float, FSlateApplication&, TSharedRef<ICursor>)
{
    const double Now = FPlatformTime::Seconds();
    if (Now < Next) return;
    Next = Now + .25;
    Refresh(Now);
}

void FToolbar::Refresh(double Now)
{
    FinishScan();
    if (auto* Review=Recorder.Interrupted())
    {
        if (SeenChanges!=Review->Changes) { SeenChanges=Review->Changes; ShowInterrupted(); }
        if (SeenActions!=Review->Actions) { SeenActions=Review->Actions; if (bClipsExpanded) RequestClips(); }
    }
    const double Budget=Recorder.BudgetMiB();
    if (!Recorder.Enabled()) {NearLimit=false;PressureSince=0;}
    else if (NearLimit ? Budget<54.4 : Budget>=57.6)
    {
        if (!PressureSince) PressureSince=Now;
        if (Now-PressureSince>=2) {NearLimit=!NearLimit; PressureSince=0;}
    }
    else PressureSince=0;
    bool AtMost=false;
    const int64 LossCount=Recorder.WindowDrops(&AtMost);
    const bool Lost=LossCount!=0;
    const FString Why=Recorder.Reason();
    const bool Short=Why==TEXT("Memory cap") || Why==TEXT("Pending saves");
    Health=(Lost || !Recorder.Failure.IsEmpty()) ? FSlateColor(FLinearColor(1,.25f,.2f)) :
        (Short || NearLimit) ? FSlateColor(FLinearColor(1,.65f,.15f)) : FSlateColor::UseForeground();
    const auto Mode=Recorder.HistoryMode();
    Compact=Mode==EHistory::Lite ? TEXT("Lite") : Mode==EHistory::Full ? TEXT("Full") :
        Mode==EHistory::Custom ? TEXT("Custom") : TEXT("Off");
    if (Recorder.Recording()) Compact=TEXT("REC ")+Compact;
    if (!Recorder.Failure.IsEmpty()) Compact+=TEXT(" ! Check");
    else if (Lost) Compact+=TEXT(" ! Gaps");
    else if (Short) Compact+=FString::Printf(TEXT(" ! %d/%d s"),int32(FMath::FloorToInt(Recorder.Kept())),Recorder.Seconds());
    else if (NearLimit) Compact+=TEXT(" ! Memory");
    Display = Recorder.Summary(LossCount,AtMost);
    if (NearLimit && !Short) Display+=TEXT(" | Near memory limit");
    if (ShowStats && Recorder.Enabled())
    {
        Stats=Recorder.Statistics(false,&StatsLine);
    }
    else { Stats.Reset(); StatsLine.Reset(); }
    Detail.Reset();
    if (Recorder.LastNetwork || (Recorder.World.IsValid() && Recorder.World->GetNetMode()!=NM_Standalone))
        Display=TEXT("Multiplayer | ")+Display;
    if (LastAlert!=Recorder.AlertRevision && !Recorder.Failure.IsEmpty())
    {
        LastAlert=Recorder.AlertRevision;
        Previous=Recorder.Message;
        NotifyRecorder(Recorder.Failure);
    }
    else if (!Recorder.Message.IsEmpty() && Previous != Recorder.Message)
    {
        Previous = Recorder.Message;
        NotifyRecorder(Previous);
    }
}

void FToolbar::Register()
{
    FToolMenuOwnerScoped Owner(this);
    auto* MenuBar = UToolMenus::Get()->ExtendMenu(TEXT("LevelEditor.LevelEditorToolBar.PlayToolBar"));
    auto Content = SNew(SHorizontalBox)
        + SHorizontalBox::Slot().AutoWidth()[
            SNew(SComboButton)
            .OnGetMenuContent_Raw(this,&FToolbar::Menu)
            .ToolTipText_Lambda([this]{return Label(Display + TEXT("\n") + (Detail.IsEmpty() ? (Detail=Recorder.Statistics(true)) : Detail));})
            .ButtonContent()[SNew(SVerticalBox)
            + SVerticalBox::Slot().AutoHeight()[SNew(STextBlock).ColorAndOpacity_Lambda([this]{return Health;}).Text_Lambda([this]{
                return Label(TEXT("PawnWire  ") + Compact + Recorder.ReportLabel() + (Recorder.bKeys && Recorder.Enabled() ? TEXT(" [Keys]") : TEXT("")));})]
            + SVerticalBox::Slot().AutoHeight()[SNew(STextBlock).MinDesiredWidth(154).Font(FAppStyle::GetFontStyle("SmallFont"))
                .Visibility_Lambda([this]{return StatsLine.IsEmpty()?EVisibility::Collapsed:EVisibility::Visible;})
                .ColorAndOpacity_Lambda([this]{return Health;}).Text_Lambda([this]{return Label(StatsLine);})]]]
        + SHorizontalBox::Slot().AutoWidth()[
            SNew(SButton).Text_Lambda([this]{
                const int32 N=FMath::FloorToInt(Recorder.Kept());
                return Label(!Recorder.CanSave() ? FString(TEXT("Save history")) : N ?
                    FString::Printf(TEXT("Save last %d s"),N) : FString(TEXT("Save last <1 s")));
            }).IsFocusable(false)
            .ToolTipText_Lambda([this]{return Label(Display);})
            .IsEnabled_Lambda([this]{return Recorder.CanSave();})
            .OnClicked_Lambda([this]{Recorder.Save(); return FReply::Handled();})]
        + SHorizontalBox::Slot().AutoWidth()[
            SNew(SButton).IsFocusable(false)
            .Text_Lambda([this]{return Label(Recorder.Recording()?TEXT("Stop"):Recorder.HistoryMode()==EHistory::Custom?TEXT("Record Custom"):TEXT("Record"));})
            .IsEnabled_Lambda([]{return GEditor && GEditor->PlayWorld != nullptr;})
            .OnClicked_Lambda([this]{Begin(); Recorder.Toggle(); return FReply::Handled();})];
    MenuBar->FindOrAddSection(TEXT("PawnWire")).AddEntry(FToolMenuEntry::InitWidget(TEXT("PawnWire.Controls"),Content,FText::GetEmpty()));
}

// One captured pointer covers every row, including rows skipped by fast mouse moves.
class SClipRows final : public SBorder
{
    friend class FClipPanelTest;
    TArray<FString> Ids;
    TSet<FString> BeforeDrag;
    int32 Anchor = INDEX_NONE;
    bool bSelect = true;
    // Include the gap in the hit-test stride so drag selection stays aligned.
    static constexpr float Height = 54.f;

    int32 Index(const FGeometry& G,const FPointerEvent& E) const
    {
        return FMath::Clamp(FMath::FloorToInt(G.AbsoluteToLocal(E.GetScreenSpacePosition()).Y / Height),0,Ids.Num()-1);
    }

    void Range(int32 End)
    {
        const auto Old=Selected;
        Selected = BeforeDrag;
        for (int32 I=FMath::Min(Anchor,End); I<=FMath::Max(Anchor,End); ++I)
        {
            if (bSelect) Selected.Add(Ids[I]);
            else Selected.Remove(Ids[I]);
        }
        if (Changed && (Old.Num()!=Selected.Num() || !Old.Includes(Selected))) Changed();
    }

public:
    SLATE_BEGIN_ARGS(SClipRows) {}
    SLATE_END_ARGS()
    TSet<FString> Selected;
    TFunction<void()> Changed;
    TFunction<FReply()> CopyCommand, RemoveSelected;
    TFunction<EClipAccess(const FString&)> Access;

    bool SupportsKeyboardFocus() const override { return true; }
    FReply OnKeyDown(const FGeometry&, const FKeyEvent& E) override
    {
        if (Selected.IsEmpty() || E.IsShiftDown() || E.IsAltDown() || E.IsCommandDown()) return FReply::Unhandled();
        if (E.IsControlDown() && E.GetKey()==EKeys::C)
            return !E.IsRepeat() && Selected.Num()==1 && CopyCommand ? CopyCommand() : FReply::Handled();
        if (!E.IsControlDown() && E.GetKey()==EKeys::Delete)
            return !E.IsRepeat() && RemoveSelected ? RemoveSelected() : FReply::Handled();
        return FReply::Unhandled();
    }

    void Construct(const FArguments&,const TArray<FReceipt>& Items)
    {
        auto Rows=SNew(SVerticalBox);
        SBorder::Construct(SBorder::FArguments().Padding(0).BorderImage(FAppStyle::GetBrush("NoBorder"))[Rows]);
        for (const auto& Item : Items)
        {
            const auto Id=Item.Id;
            const FString Summary=Item.bMultiplayer ? TEXT("[Multiplayer]  ")+Item.Summary : Item.Summary;
            Ids.Add(Id);
            const FString Stamp=FText::AsDateTime(Item.SavedUtc,TEXT("yyyy-MM-dd HH:mm:ss")).ToString();
            auto Header=SNew(SHorizontalBox)
                + SHorizontalBox::Slot().AutoWidth().VAlign(VAlign_Center)[
                    SNew(STextBlock).Font(FCoreStyle::GetDefaultFontStyle("Bold",10)).Text(Label(Stamp))]
                + SHorizontalBox::Slot().FillWidth(1).VAlign(VAlign_Center).Padding(12,0)[
                    SNew(STextBlock).Font(FAppStyle::GetFontStyle("SmallFont")).ColorAndOpacity(FSlateColor::UseSubduedForeground())
                    .OverflowPolicy(ETextOverflowPolicy::Ellipsis).Text(Label(Id))]
                + SHorizontalBox::Slot().AutoWidth().VAlign(VAlign_Center)[
                    SNew(SBorder).Padding(7,1).BorderImage(FAppStyle::GetBrush("WhiteBrush"))
                    .BorderBackgroundColor(FStyleColors::Header)[
                        SNew(STextBlock).Font(FCoreStyle::GetDefaultFontStyle("Bold",9)).Text_Lambda([this,Id]{
                            const auto State=Access ? Access(Id) : EClipAccess::Private;
                            return Label(State==EClipAccess::Withdrawn ? TEXT("Withdrawn") :
                                State==EClipAccess::Shared ? TEXT("Shared") : TEXT("Private"));
                        })]];
            auto Content=SNew(SHorizontalBox)
                + SHorizontalBox::Slot().AutoWidth().VAlign(VAlign_Center).Padding(0,0,10,0)[
                    // The row owns mouse capture and keyboard focus, including over the check mark.
                    SNew(SCheckBox).Visibility(EVisibility::HitTestInvisible).IsFocusable(false)
                    .IsChecked_Lambda([this,Id]{
                        return Selected.Contains(Id) ? ECheckBoxState::Checked : ECheckBoxState::Unchecked;
                    })]
                + SHorizontalBox::Slot().FillWidth(1).VAlign(VAlign_Center)[
                    SNew(SVerticalBox)
                    + SVerticalBox::Slot().AutoHeight()[Header]
                    + SVerticalBox::Slot().AutoHeight().Padding(0,3,0,0)[
                        SNew(STextBlock).Text(Label(Summary)).OverflowPolicy(ETextOverflowPolicy::Ellipsis)]];
            Rows->AddSlot().AutoHeight()[SNew(SBox).HeightOverride(Height).Padding(0,2)[
                SNew(SBorder).Padding(10,4).VAlign(VAlign_Center)
                .ToolTipText(Label(Summary+TEXT("\nID  ")+Id))
                .BorderImage(FAppStyle::GetBrush("WhiteBrush"))
                .BorderBackgroundColor_Lambda([this,Id]{
                    return Selected.Contains(Id) ? FStyleColors::Select : FStyleColors::Recessed;
                })[Content]]];
        }
    }

    void All(bool Enable)
    {
        Anchor=INDEX_NONE;
        Selected.Reset();
        if (Enable) for (const auto& Id : Ids) Selected.Add(Id);
        if (Changed) Changed();
    }

    virtual FReply OnMouseButtonDown(const FGeometry& G,const FPointerEvent& E) override
    {
        if (Ids.IsEmpty() || E.GetEffectingButton()!=EKeys::LeftMouseButton) return FReply::Unhandled();
        int32 I=Index(G,E);
        BeforeDrag=Selected;
        if (E.IsShiftDown() && Anchor!=INDEX_NONE) bSelect=true;
        else { Anchor=I; bSelect=!Selected.Contains(Ids[I]); }
        Range(I);
        return FReply::Handled().SetUserFocus(AsShared()).CaptureMouse(SharedThis(this));
    }

    FReply OnMouseButtonDoubleClick(const FGeometry& G,const FPointerEvent& E) override
    {
        // Slate sends this instead of the second button-down on rapid clicks.
        return OnMouseButtonDown(G,E);
    }

    virtual FReply OnMouseMove(const FGeometry& G,const FPointerEvent& E) override
    {
        if (!HasMouseCapture() || Anchor==INDEX_NONE) return FReply::Unhandled();
        Range(Index(G,E));
        return FReply::Handled();
    }

    virtual FReply OnMouseButtonUp(const FGeometry&,const FPointerEvent& E) override
    {
        if (HasMouseCapture() && E.GetEffectingButton()==EKeys::LeftMouseButton)
            return FReply::Handled().ReleaseMouseCapture();
        return FReply::Unhandled();
    }
};

#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
IMPLEMENT_SIMPLE_AUTOMATION_TEST(FClipPanelTest,"PawnWire.TestHost.ClipPanel",
    EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)

// The editor was started with a clip folder of its own, so nothing here can reach the user's clips.
static bool OwnClips()
{
    return FParse::Param(FCommandLine::Get(),TEXT("PawnWirePanelCheck")) &&
        FPaths::GetCleanFilename(FPlatformMisc::GetEnvironmentVariable(TEXT("LOCALAPPDATA"))).StartsWith(TEXT("PWPanelCheck-"));
}

#include "RecordingControls.inl"
#include "ReviewTrial.inl"
#include "KilledStore.inl"

bool FClipPanelTest::RunTest(const FString&)
{
    const bool Isolated = OwnClips();
    if (Isolated && FApp::IsUnattended())
    {
        {
            // The choice to keep a copy on disk, through the panel's own checkbox.
            auto Input=MakeUnique<FRecorder>();
            FToolbar Bar(*Input);
            const auto Menu=Bar.Menu();
            TSharedPtr<SCheckBox> Last;     // The one around the text, which the walk enters just before it.
            TFunction<TSharedPtr<SCheckBox>(SWidget&)> Find=[&](SWidget& Widget)->TSharedPtr<SCheckBox>{
                FChildren* Children=Widget.GetChildren();
                for (int32 I=0; I<Children->Num(); ++I)
                {
                    const auto Child=Children->GetChildAt(I);
                    if (Child->GetType()==FName(TEXT("SCheckBox"))) Last=StaticCastSharedRef<SCheckBox>(Child);
                    if (Child->GetType()==FName(TEXT("STextBlock")) &&
                        StaticCastSharedRef<STextBlock>(Child)->GetText().ToString()==TEXT("Keep a disk copy of recent history"))
                        return Last;
                    if (auto Found=Find(*Child)) return Found;
                }
                return nullptr;
            };
            const auto Box=Find(*Menu);
            if (TestTrue(TEXT("disk copy checkbox"),Box.IsValid()))
            {
                TestTrue(TEXT("starts unchecked"),!Box->IsChecked() && !Input->Protecting());
                Input->SetMode(EHistory::Lite);
                Box->ToggleCheckedState();
                TestTrue(TEXT("a click turns it on"),Input->Protecting());
                Bar.ShowStats=true;
                Bar.Refresh(FPlatformTime::Seconds());
                TestTrue(TEXT("toolbar statistics name the copy"),Bar.StatsLine.EndsWith(TEXT("  Disk waiting")));
                Input->SetMode(EHistory::Off);
                Box->SlatePrepass(1);     // Slate keeps the last answer until the widget is laid out again.
                TestTrue(TEXT("Off greys it out and keeps it checked"),!Box->IsEnabled() && Box->IsChecked());
                Input->SetMode(EHistory::Full);
                Box->SlatePrepass(1);
                TestTrue(TEXT("the next mode finds it checked"),Box->IsEnabled() && Box->IsChecked());
                Input->SetProtection(false);
                Bar.Refresh(FPlatformTime::Seconds());
                TestTrue(TEXT("no copy, no statistics of it"),!Bar.StatsLine.Contains(TEXT("Disk")));
            }
        }
        {
            auto Input=MakeUnique<FRecorder>();
            Input->SetMode(EHistory::Lite);
            Input->Current=MakeShared<FChunk>();
            Input->Current->Start=FPlatformTime::Seconds();
            FToolbar Indicator(*Input);
            for (int32 I=0; I<120; ++I)
            {
                auto Conflict=Input->Make(TEXT("actions"),TEXT("name_conflict"),TEXT("mapping"));
                Conflict.Action=TEXT("IA_Shared");
                Input->Add(MoveTemp(Conflict));
            }
            Indicator.Refresh(FPlatformTime::Seconds());
            TestTrue(TEXT("name conflict stays neutral"),!Indicator.Health.IsColorSpecified() &&
                Indicator.Display.Contains(TEXT("Duplicate action names skipped: IA_Shared")));
            Input->LastActionConflict-=Input->Seconds()+1;
            Input->Drop(TEXT("actions"));
            Indicator.Refresh(FPlatformTime::Seconds());
            TestTrue(TEXT("real loss red, old conflict gone"),Indicator.Health.IsColorSpecified() &&
                Indicator.Health.GetSpecifiedColor()==FLinearColor(1,.25f,.2f) &&
                !Indicator.Display.Contains(TEXT("Duplicate action names skipped")));
        }
        CheckRollingWriter(*this);
        CheckSparseIndex(*this);
        FRecorderTrial::TimeSeals(*this);
        FRecorderTrial::CheckHistory(*this);
        FRecorderTrial::FixedClip(*this);
        {
            // The names which live reading never shows are never recorded either.
            auto* World=GEditor->GetEditorWorldContext().World();
            FActorSpawnParameters Spawn;
            Spawn.ObjectFlags=RF_Transient;
            auto* Body=World->SpawnActor<ACharacter>(Spawn);
            auto* Controller=World->SpawnActor<APlayerController>(Spawn);
            auto* Facts=NewObject<UPawnWireTestPrivate>(Body,NAME_None,RF_Transient);
            auto Reader=MakeUnique<FRecorder>();
            Reader->Mode=EHistory::Full;
            Reader->Player=Body;
            Reader->Probes.Discover(*Reader,Controller);
            TArray<FString> Watched;
            for (const auto& Watch:Reader->Probes.Fields)
                if (Watch.Object.Get()==Facts) Watched.Add(Watch.Property->GetName());
            TestEqual(TEXT("private names stay out of recordings"),FString::Join(Watched,TEXT(",")),FString(TEXT("PlainCount")));
            Reader->Mode=EHistory::Off;
            Reader->Player.Reset();
            Body->Destroy();
            Controller->Destroy();
        }
        if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireJournalTrial")))
        {
            TestTrue(TEXT("journal corpus"),Journal::Corpus());
            // The panel's badge and list come from the same state which the trial drives.
            TUniquePtr<FToolbar> Panel;
            TSharedPtr<SWidget> Popup;
            auto Badge=[&](FRecorder& Owner){
                if (!Panel) { Panel=MakeUnique<FToolbar>(Owner); Popup=Panel->Menu(); }
                Panel->Refresh(FPlatformTime::Seconds());
                return Panel->Interrupted();
            };
            TestTrue(TEXT("interrupted recordings"),ReviewTrial(*this,Badge));
            // The list's own buttons. An unattended editor answers a dialog with its default, which declines Discard.
            FString Id;
            TArray<FString> Left;
            TestTrue(TEXT("a recording to click on"),Journal::Leave(Id));
            Left.Add(Id);
            ON_SCOPE_EXIT {
                for (const auto& Folder:Left) IFileManager::Get().DeleteDirectory(*(FClipWriter::Directory()/Folder),false,true);
            };
            auto Owner=MakeUnique<FRecorder>();
            Owner->FindInterrupted();
            FToolbar Clicked(*Owner);
            auto Opened=Clicked.Menu();
            auto* State=Owner->Interrupted();
            auto Wait=[&]{
                const double End=FPlatformTime::Seconds()+20;
                do
                {
                    Owner->Update();
                    Clicked.Refresh(FPlatformTime::Seconds());
                    FPlatformProcess::Sleep(.01f);
                }
                while (FPlatformTime::Seconds()<End && (State->Busy() || State->Scanning() || Owner->Pending));
                Clicked.Refresh(FPlatformTime::Seconds());
            };
            auto Click=[&](const TCHAR* Text){
                auto Body=Clicked.InterruptedBody.Pin();
                auto Button=Body ? FindButton(*Body,Text) : nullptr;
                if (Button) Button->SimulateClick();
                return TestTrue(FString::Printf(TEXT("the list has %s"),Text),Button.IsValid());
            };
            auto Files=[&]{
                TArray<FString> Names;
                IFileManager::Get().FindFiles(Names,*(FClipWriter::Directory()/Id/TEXT("*")),true,true);
                Names.Sort();
                return FString::Join(Names,TEXT(","));
            };
            Wait();
            if (TestTrue(TEXT("newest first"),State->Items.Num() && State->Items[0].Id==Id) && Click(TEXT("Check")))
            {
                TestTrue(TEXT("Check works on its own item"),State->Working(Id));
                Wait();
                if (Click(TEXT("Discard")))
                {
                    Wait();
                    TestEqual(TEXT("declined Discard keeps everything"),Files(),FString(TEXT("blocks.bin,journal.bin")));
                }
                if (Click(TEXT("Recover")))
                {
                    Wait();
                    TestTrue(TEXT("Recover publishes and leaves the list"),!State->Find(Id) &&
                        Files()==TEXT("blocks.bin,manifest.json"));
                }
            }
            // A save which could not be published appears by itself, and its own button finishes it.
            ++Owner->Pending;
            TestTrue(TEXT("a kept save"),Journal::Leave(Id,Journal::ELeft::Complete,&Owner->Writer));
            Left.Add(Id);
            Wait();
            TestEqual(TEXT("kept whole"),Files(),FString(TEXT("blocks.bin,journal.bin,manifest.json.part")));
            if (TestTrue(TEXT("the kept save is listed"),State->Items.Num() && State->Items[0].Id==Id) && Click(TEXT("Check")))
            {
                Wait();
                if (Click(TEXT("Finish save"))) Wait();
                TestTrue(TEXT("Finish save publishes"),!State->Find(Id) && Files()==TEXT("blocks.bin,manifest.json"));
            }
            TestTrue(TEXT("a published clip with its journal"),Journal::Leave(Id,Journal::ELeft::Published));
            Left.Add(Id);
            State->Rescan();
            Wait();
            if (TestTrue(TEXT("the leftover is listed"),State->Items.Num() && State->Items[0].Id==Id) && Click(TEXT("Check")))
            {
                Wait();
                if (Click(TEXT("Finish cleanup"))) Wait();
                TestTrue(TEXT("Finish cleanup removes the journal"),!State->Find(Id) && Files()==TEXT("blocks.bin,manifest.json"));
            }
            TestTrue(TEXT("a recording without its data"),Journal::Leave(Id,Journal::ELeft::Unproven));
            Left.Add(Id);
            State->Rescan();
            Wait();
            if (TestTrue(TEXT("it is listed"),State->Items.Num() && State->Items[0].Id==Id) && Click(TEXT("Check")))
            {
                Wait();
                TestTrue(TEXT("it can only be discarded"),State->Items[0].Describe().Contains(TEXT("can only be discarded")) &&
                    State->Items[0].Offers(Recovery::EAction::Discard) && !State->Items[0].Offers(Recovery::EAction::Recover));
                if (Click(TEXT("Discard"))) Wait();
                TestEqual(TEXT("declined, it stays"),Files(),FString(TEXT("blocks.bin,journal.bin")));
            }
            // Opened again with a list still unfolded, the panel looks at the store again. Folded, it does not.
            for (bool* List:{&Clicked.bInterruptedExpanded,&Clicked.bClipsExpanded})
            {
                Clicked.bInterruptedExpanded=Clicked.bClipsExpanded=false;
                TestTrue(TEXT("a recording left while the panel was closed"),Journal::Leave(Id));
                Left.Add(Id);
                Opened=Clicked.Menu();
                TestTrue(TEXT("folded lists scan nothing"),!State->Scanning() && !State->Find(Id));
                *List=true;
                Opened=Clicked.Menu();
                TestTrue(TEXT("an open list scans again"),State->Scanning());
                Wait();
                TestTrue(TEXT("and shows the new recording"),State->Items.Num() && State->Items[0].Id==Id);
            }
            UE_LOG(LogTemp,Display,TEXT("PW_REVIEW buttons left=%d message=%s"),Left.Num(),*State->Message);
            Owner->Shutdown();
        }
        {
            auto Meter=MakeUnique<FRecorder>();
            Meter->SetMode(EHistory::Lite);
            Meter->Current=MakeShared<FChunk>();
            auto& Chunk=*Meter->Current;
            for (int Pass=0; Pass<2; ++Pass)
                for (int I=0; I<24; ++I)
                    Meter->Probes.Changed(*Meter,TEXT("state"),TEXT("Door"),FString::FromInt(I),TEXT("Open"),true);
            if (!TestEqual(TEXT("all refreshes retained"),Chunk.Rows.Num(),48)) return false;
            for (int I=0; I<24; ++I)
                TestTrue(TEXT("shared immutable baseline"),Chunk.Rows[I].Detail==Chunk.Rows[24+I].Detail);
            Meter->Probes.Changed(*Meter,TEXT("state"),TEXT("Door"),TEXT("0"),TEXT("open"),false);
            TestTrue(TEXT("case-only change retained"),Chunk.Rows.Last().Kind==TEXT("change"));
            Meter->Probes.Changed(*Meter,TEXT("state"),TEXT("Door"),TEXT("0"),TEXT("open"),true);
            TestFalse(TEXT("no previous value in refresh"),Chunk.Rows.Last().Detail->HasField(TEXT("before")));
            const int64 Resident=Chunk.Compact();
            // Rows which share one baseline are charged for it once each, not for a 6 KiB block per row.
            TestTrue(TEXT("smaller poll charge"),Resident<48*6144);
            FChunk Sparse;
            Sparse.Rows.SetNum(8);
            int32 I=0;
            for (auto Track:{TEXT("motion"),TEXT("input"),TEXT("aim"),TEXT("peers"),TEXT("contacts"),
                            TEXT("markers"),TEXT("diagnostics"),TEXT("fx")}) Sparse.Rows[I++].Track=Track;
            Sparse.Held.Add(TEXT("released"),FVector::ZeroVector);
            const int64 Compact=Sparse.Compact();
            TestEqual(TEXT("no zero-action credit"),Sparse.IndexCost(),8*FBlockIndex::Charge);
            UE_LOG(LogTemp,Display,TEXT("PW_COMPACT sparse=%lld index=%lld previous_index=32768 poll=%lld"),
                Compact,Sparse.IndexCost(),Resident);
            Meter->Clear();
        }
        {
            auto Heavy=MakeUnique<FRecorder>();
            Heavy->SetMode(EHistory::Full);
            Heavy->Current=MakeShared<FChunk>();
            auto Payload=MakeShared<FJsonObject>();
            for (int I=0;I<20;++I)
            {
                auto Child=MakeShared<FJsonObject>();
                Child->SetStringField(FString::ChrN(50,TEXT('k')),FString::ChrN(30,TEXT('v')));
                Payload->SetObjectField(FString::ChrN(48,TEXT('p'))+FString::FromInt(I),Child);
            }
            for (int I=0;I<300;++I)
            {
                auto E=Heavy->Make(TEXT("adapters"),TEXT("snapshot"),TEXT("test"));
                E.Detail=Payload;
                Heavy->Add(MoveTemp(E));
            }
            for (int I=0;I<8200;++I) Heavy->Add(Heavy->Make(TEXT("input"),TEXT("press"),TEXT("test")));
            auto& Block=*Heavy->Current;
            const int64 Charge=Block.Compact()+Block.IndexCost();
            TestTrue(TEXT("bounded nested provider"),Charge<=(4ll<<20));
            TestTrue(TEXT("loss storm stays small"),Block.Losses.Num()>=FTrackLosses::ExactLosses &&
                Block.Losses.Num()<FTrackLosses::ExactLosses+64 && Block.LedgerBytes()<(64<<10));
            UE_LOG(LogTemp,Display,TEXT("PW_COMPACT nested_charge=%lld rows=%d"),Charge,Block.Rows.Num());
            Heavy->Clear();
        }
        FHistoryProfile Empty;
        for (auto& Option:Empty.Values) Option.Value=TEXT("off");
        TestFalse(TEXT("no marker-only profile"),Empty.Valid());
        for (const auto& Selected:HistoryOptions)
        {
            auto Probe=MakeUnique<FRecorder>();
            auto Policy=Empty;
            Policy.Values.FindChecked(Selected.Track)=Selected.Full;
            Probe->ApplyProfile(Policy);
            Probe->Current=MakeShared<FChunk>();
            Probe->Current->Start=FPlatformTime::Seconds();
            int32 Live=0;
            Probe->OnEvidence=[&Live](const FObservation&){++Live;};
            for (const auto& O:HistoryOptions)
            {
                const FName Track(O.Track);
                const bool Keep=Track==FName(Selected.Track);
                TestEqual(TEXT("isolated track gate"),Probe->Retains(Track),Keep);
                auto Event=Probe->Make(Track,TEXT("fixture"),TEXT("test"));
                TestEqual(TEXT("row admission"),Probe->Add(MoveTemp(Event))!=INDEX_NONE,Keep);
                Probe->Drop(Track);
            }
            TestEqual(TEXT("only selected track stored"),Probe->Current->Rows.Num(),1);
            TestEqual(TEXT("no disabled loss"),Probe->WindowDrops(),int64(1));
            TestEqual(TEXT("retention independent of live callbacks"),Live,3);
            Probe->ApplyProfile(Empty);
            TestTrue(TEXT("invalid apply preserves buffer"),Probe->Current.IsValid());
            Probe->Clear();
        }
        // Drive real seals with deterministic wall times on both sides of a cut.
        for (int Seconds:{1,2,3,30,73,180,300,600})
        for (double Offset:{-.001,.001})
        {
            auto Trial=MakeUnique<FRecorder>();
            Trial->SetMode(EHistory::Lite);
            Trial->SetSeconds(Seconds);
            const double End=FPlatformTime::Seconds();
            const double Start=End-Seconds;
            Trial->Begin=Start-2+Offset;
            Trial->Seal(Trial->Begin);
            for (double At=Trial->Begin+2;At<End;At+=2)
            {
                auto E=Trial->Make(TEXT("markers"),TEXT("bookmark"),TEXT("test"));
                E.Time=At;
                Trial->Add(MoveTemp(E));
                Trial->Seal(At);
                Trial->Writer.Shutdown();
            }
            Trial->Ended=End;
            Trial->Seal(End);
            TestEqual(TEXT("requested duration kept"),Trial->Kept(),double(Seconds));
            TestTrue(TEXT("expired blocks evicted"),Trial->History.Num()<=Seconds/2+1);
            TestTrue(TEXT("normal expiry"),Trial->Reason().IsEmpty());
            Trial->Ended=0;
            Trial->Drop(TEXT("diagnostics"),2);
            Trial->Seal(FPlatformTime::Seconds());
            Trial->Drop(TEXT("diagnostics"),3);
            Trial->Seal(FPlatformTime::Seconds());
            Trial->Drop(TEXT("diagnostics"),4);
            TestEqual(TEXT("loss across seals"),Trial->WindowDrops(),int64(9));
            Trial->Ended=FPlatformTime::Seconds()+Seconds+1;
            TestEqual(TEXT("loss expiry"),Trial->WindowDrops(),int64(0));
            Trial->Ended=End;
            Trial->SetSeconds(1);
            Trial->SetSeconds(600);
            TestEqual(TEXT("growth cannot restore expired history"),Trial->Kept(),1.);
            Trial->Writer.Shutdown();
            Trial->Clear();
            TestEqual(TEXT("all credits returned"),Trial->Writer.Budget->Used.load(),int64(FCaptureBudget::Headroom));
        }
    }
    if (!FApp::IsUnattended() || (!Isolated && !(PW_TEST_HOST && FParse::Param(FCommandLine::Get(),TEXT("PawnWireTestHost"))))) return true;
    auto R=MakeUnique<FRecorder>();
    R->EveryTick(true);
    R->SelectReport(TEXT("example"),false,false);
    R->ResetReportSession();
    TestTrue(TEXT("PIE end retains every-tick preference and exclusions"),
        R->EveryTick() && !R->Selected(TEXT("example"),false));
    R->EveryTick(false);
    R->ResetReportSession();
    TestFalse(TEXT("PIE end retains opt-out"),R->EveryTick());
    R->SetMode(EHistory::Lite);
    R->Enter(GEditor->GetEditorWorldContext().World(),TEXT("test"),nullptr,0);
    R->SetKeys(true);
    R->Button(EKeys::Z,true,TEXT("test"));
    R->SetKeys(false);
    R->Button(EKeys::X,true,TEXT("test"));
    TestTrue(TEXT("still saving history"),R->CanSave());
    for (int I=0;I<3;++I) R->Save();
    R->Shutdown();
    R->Update();
    if (!TestEqual(TEXT("saved clips"),R->Library.Num(),3)) return false;

    // Only the three fresh receipts are eligible for this test. Never load the user's library.
    auto Rows=SNew(SClipRows,R->Library);
    const FGeometry Geometry=FGeometry::MakeRoot(FVector2f(500,3*SClipRows::Height),FSlateLayoutTransform());
    const TSet<FKey> Buttons{EKeys::LeftMouseButton};
    const FPointerEvent Click(0,FVector2f(10,12),FVector2f(10,12),Buttons,EKeys::LeftMouseButton,0,FModifierKeysState());
    Rows->OnMouseButtonDown(Geometry,Click);
    TestTrue(TEXT("First click selects immediately"),Rows->Selected.Contains(R->Library[0].Id));
    Rows->OnMouseButtonDoubleClick(Geometry,Click);
    TestTrue(TEXT("Rapid second click deselects immediately"),Rows->Selected.IsEmpty());
    Rows->OnMouseButtonDown(Geometry,Click);
    Rows->OnMouseButtonDoubleClick(Geometry,Click);
    TestTrue(TEXT("Repeated rapid clicks remain balanced"),Rows->Selected.IsEmpty());
    for (int32 I=0; I<3; ++I)
    {
        const FVector2f Point(10,(I+1)*SClipRows::Height-1);
        const FPointerEvent Pointer(0,Point,Point,Buttons,EKeys::LeftMouseButton,0,FModifierKeysState());
        TestEqual(TEXT("row selection includes its bottom spacing"),Rows->Index(Geometry,Pointer),I);
    }
    Rows->BeforeDrag.Reset();
    Rows->Anchor=2;
    Rows->bSelect=true;
    Rows->Range(1);
    TestEqual(TEXT("reverse drag"),Rows->Selected.Num(),2);
    int32 Copies=0, Deletes=0;
    Rows->CopyCommand=[&]{++Copies; return FReply::Handled();};
    Rows->RemoveSelected=[&]{++Deletes; return FReply::Handled();};
    FModifierKeysState Ctrl(false,false,true,false,false,false,false,false,false);
    auto Key=[&](FKey Button,bool Repeat=false){
        Rows->OnKeyDown(FGeometry(), FKeyEvent(Button,Button==EKeys::C ? Ctrl : FModifierKeysState(),0,Repeat,0,0));
    };
    Key(EKeys::C);
    Key(EKeys::Delete);
    Key(EKeys::Delete,true);
    TestEqual(TEXT("No multi-copy"),Copies,0);
    TestEqual(TEXT("One delete request"),Deletes,1);
    const FString Keep=R->Library[0].Id;
    const FString Dir=FClipWriter::Directory()/Keep;
    FString Manifest;
    FFileHelper::LoadFileToString(Manifest,*(Dir/TEXT("manifest.json")));
    TestTrue(TEXT("keys retained after disabling"),Manifest.Contains(TEXT("\"viewport_keys\":true")));
    TestTrue(TEXT("only resume, Z down and reset captured"),Manifest.Contains(TEXT("\"keys\":3")));
    R->RemoveClips(Rows->Selected);
    R->Shutdown();
    R->Update();
    if (!TestEqual(TEXT("one remaining"),R->Library.Num(),1)) return false;
    const FString Extra=Dir/TEXT("test-unrelated.txt");
    if (!FFileHelper::SaveStringToFile(TEXT("test"),*Extra)) return false;
    R->RemoveClips({Keep});
    R->Shutdown();
    R->Update();
    TestTrue(TEXT("unexpected file protected"),IFileManager::Get().FileExists(*Extra));
    IFileManager::Get().Delete(*Extra);
    TestTrue(TEXT("shared clip"),R->Share(Keep,true,TEXT("test"),TEXT("diagnostics")));
    Rows->All(false);
    Rows->Selected.Add(Keep);
    Key(EKeys::C);
    Key(EKeys::C,true);
    TestEqual(TEXT("Single copy"),Copies,1);
    TestTrue(TEXT("Withdraw"),R->Share(Keep,false,TEXT(""),TEXT("")));
    TestFalse(TEXT("No live grant"),IFileManager::Get().FileExists(*(Dir/TEXT("shared.json"))));
    if (Isolated) R->LoadLibrary();
    if (!TestEqual(TEXT("Clip retained"),R->Library.Num(),1)) return false;
    const auto Item=R->Library[0];
    TestTrue(TEXT("Withdrawn status"),Item.Access==EClipAccess::Withdrawn);
    TestTrue(TEXT("Saved mode and settings"),Item.Summary.Contains(TEXT("Save / Lite")) && Item.Details.Contains(TEXT("Every-tick")));
    TestTrue(TEXT("Settings retained"),Item.Note==TEXT("test") && Item.Exclusions==TEXT("diagnostics"));
    TestTrue(TEXT("Restore"),R->Share(Keep,true,Item.Note,Item.Exclusions));
    TestTrue(TEXT("Grant restored"),IFileManager::Get().FileExists(*(Dir/TEXT("shared.json"))));
    TestTrue(TEXT("Withdraw before removal"),R->Share(Keep,false,TEXT(""),TEXT("")));
    R->RemoveClips({Keep});
    R->Shutdown();
    R->Update();
    TestFalse(TEXT("single clip removed"),IFileManager::Get().DirectoryExists(*Dir));
    if (Isolated)
    {
        auto Custom=MakeUnique<FRecorder>();
        FHistoryProfile Settings(true);
        Settings.Values.FindChecked(TEXT("contacts"))=TEXT("off");
        Settings.Values.FindChecked(TEXT("environment"))=TEXT("basic");
        Custom->Warn(TEXT("first failure"));
        Custom->Warn(TEXT("second failure"));
        Custom->ApplyProfile(Settings);
        TestEqual(TEXT("apply retains latest alert"),Custom->Failure,FString(TEXT("second failure")));
        for (int I=0;I<16;++I) Custom->RefuseSave(TEXT("busy"));
        TestEqual(TEXT("coalesced refusals"),Custom->Refusals,16);
        Custom->DismissWarning();
        TestEqual(TEXT("temporary refusal preserves receipt"),Custom->Failure,FString(TEXT("second failure")));
        Custom->DismissWarning();
        TestEqual(TEXT("prior receipt still available"),Custom->Failure,FString(TEXT("first failure")));
        Custom->DismissWarning();
        TestTrue(TEXT("alert dismissed"),Custom->Failure.IsEmpty());
        Custom->SetSeconds(600);
        Custom->SetSeconds(601);
        TestEqual(TEXT("invalid duration leaves preference"),Custom->Seconds(),600);
        Custom->SetSeconds(1);
        Custom->Enter(GEditor->GetEditorWorldContext().World(),TEXT("test"),nullptr,0);
        TestFalse(TEXT("contact capture disabled"),Custom->Retains(TEXT("contacts")));
        Custom->SetKeys(true);
        Custom->Button(EKeys::Z,true,TEXT("test"));
        Custom->InputFocus(true);
        Custom->Button(EKeys::X,true,TEXT("test"));
        Custom->InputFocus(false);
        Custom->SetKeys(false);
        Custom->Save();
        Custom->Toggle();
        Custom->Toggle();
        Custom->Shutdown();
        Custom->Update();
        Custom->LoadLibrary();
        if (!TestEqual(TEXT("custom manual and rolling"),Custom->Library.Num(),2)) return false;
        for (const auto& Saved:Custom->Library)
        {
            TestTrue(TEXT("Custom receipt"),Saved.Summary.Contains(TEXT("Custom")));
            TestTrue(TEXT("Custom details"),Saved.Details.Contains(TEXT("Enabled  ")) &&
                Saved.Details.Contains(TEXT("Disabled (custom)")) && Saved.Details.Contains(TEXT("contacts")));
            TestTrue(TEXT("isolated grant"),Custom->Share(Saved.Id,true,TEXT("fixture"),TEXT("diagnostics")));
            UE_LOG(LogTemp,Display,TEXT("PW_CUSTOM %s"),*Saved.Id);
        }
    }
    return true;
}

// The library scan and Delete must both reject excessive nesting. See WireJson.h.
IMPLEMENT_SIMPLE_AUTOMATION_TEST(FForeignClipTest,"PawnWire.TestHost.ForeignClips",
    EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)

bool FForeignClipTest::RunTest(const FString&)
{
    int32 Levels = 0;
    if (!OwnClips() || !FParse::Value(FCommandLine::Get(),TEXT("PawnWireNesting="),Levels)) return true;
    const FString Plain=TEXT("00000000000000a1"), Foreign=TEXT("00000000000000b1");
    auto Plant=[](const FString& Id,const FString& Extra) {
        const FString Text=TEXT("{\"schema\":1,\"id\":\"")+Id+TEXT("\",\"project\":\"")+FApp::GetProjectName()+
            TEXT("\",\"duration\":2,\"drops\":0,\"blocks\":[{\"file\":\"00001.json\",\"n\":1}],\"x\":")+Extra+TEXT("}");
        return FFileHelper::SaveStringToFile(Text,*(FClipWriter::Directory()/Id/TEXT("manifest.json")));
    };
    // Brackets inside a text are not nesting, also after an escaped quote.
    if (!Plant(Plain,TEXT("\"\\\"")+FString::ChrN(5000,TEXT('['))+TEXT("\\\\\"")) ||
        !Plant(Foreign,FString::ChrN(Levels,TEXT('['))+FString::ChrN(Levels,TEXT(']')))) return false;
    auto R=MakeUnique<FRecorder>();
    UE_LOG(LogTemp,Display,TEXT("PW_FOREIGN open %d"),Levels);
    FToolbar Panel(*R);
    const double Start=FPlatformTime::Seconds();
    auto Popup=Panel.Menu();
    UE_LOG(LogTemp,Display,TEXT("PW_MENU construct_ms=%.3f"),(FPlatformTime::Seconds()-Start)*1000);
    auto Choices=Panel.CustomSettings();
    TestTrue(TEXT("opening does not enumerate clips"),!Panel.Scan.IsValid() && R->Library.IsEmpty());
    Panel.bClipsExpanded=true;
    Panel.RequestClips();
    if (!Panel.Scan.IsValid()) return false;
    Panel.Scan.Wait();
    ++R->LibraryRevision;
    Panel.FinishScan();
    if (!TestTrue(TEXT("obsolete scan retried"),Panel.Scan.IsValid() && R->Library.IsEmpty())) return false;
    Panel.Scan.Wait();
    Panel.FinishScan();
    auto Listed=[&](const FString& Id){ return R->Library.ContainsByPredicate([&](const FReceipt& C){return C.Id==Id;}); };
    UE_LOG(LogTemp,Display,TEXT("PW_FOREIGN opened plain=%d foreign=%d"),Listed(Plain),Listed(Foreign));
    TestTrue(TEXT("a clip with brackets in a text is listed"),Listed(Plain));
    TestFalse(TEXT("a manifest that nests too deep is not listed"),Listed(Foreign));
    R->RemoveClips({Plain,Foreign});
    R->Shutdown();
    R->Update();
    auto Left=[](const FString& Id){ return IFileManager::Get().DirectoryExists(*(FClipWriter::Directory()/Id)); };
    UE_LOG(LogTemp,Display,TEXT("PW_FOREIGN deleted plain=%d foreign=%d"),!Left(Plain),!Left(Foreign));
    TestFalse(TEXT("the plain clip is deleted"),Left(Plain));
    TestTrue(TEXT("a manifest that cannot be read is left alone"),Left(Foreign));
    return true;
}
#endif

static TSharedRef<SBorder> ChoiceFrame(TFunction<bool()> Selected)
{
    return SNew(SBorder).Padding(1.5f).BorderImage(FAppStyle::GetBrush("WhiteBrush"))
        .BorderBackgroundColor_Lambda([Selected]{
            return Selected() ? FLinearColor(.09f,.43f,1.f,.75f) : FLinearColor::Transparent;
        });
}

void FToolbar::Confirm(const TSharedRef<SBox>& Box,const FString& Message,TFunction<void()> Apply)
{
    const TWeakPtr<SBox> Weak=Box;
    const auto Epoch=Recorder.CaptureEpoch;
    const auto World=Recorder.World;
    Box->SetContent(SNew(SBorder).BorderImage(FAppStyle::GetBrush("WhiteBrush"))
        .BorderBackgroundColor(FLinearColor(.34f,.15f,.015f,.95f)).Padding(10,7)
        [SNew(SHorizontalBox)
        + SHorizontalBox::Slot().AutoWidth().VAlign(VAlign_Center).Padding(0,0,8,0)
            [SNew(SImage).Image(FAppStyle::GetBrush("Icons.Warning"))]
        + SHorizontalBox::Slot().FillWidth(1).VAlign(VAlign_Center).Padding(0,0,8,0)
            [SNew(STextBlock).AutoWrapText(true).ColorAndOpacity(FLinearColor::White).Text(Label(Message))]
        + SHorizontalBox::Slot().AutoWidth()[SNew(SButton).Text(Label(TEXT("Cancel")))
            .OnClicked_Lambda([Weak]{
                if (auto Panel=Weak.Pin()) Panel->SetContent(SNullWidget::NullWidget);
                return FReply::Handled();})]
        + SHorizontalBox::Slot().AutoWidth()[SNew(SButton).Text(Label(TEXT("Apply")))
            .OnClicked_Lambda([this,Weak,Epoch,World,Apply]{
                if (auto Panel=Weak.Pin())
                {
                    if (!Recorder.Locked() && Epoch==Recorder.CaptureEpoch && World==Recorder.World) Apply();
                    Panel->SetContent(SNullWidget::NullWidget);
                }
                return FReply::Handled();})]]);
}

void FToolbar::SetDuration(const FString& Value)
{
    auto Box=Confirmation.Pin();
    if (!Box || Recorder.Locked()) return;
    Box->SetContent(SNullWidget::NullWidget);
    const int32 N=Value.Len()<=3 && Value.IsNumeric() && !Value.Contains(TEXT(".")) &&
        !Value.StartsWith(TEXT("+")) ? FCString::Atoi(*Value) : 0;
    if (N<1 || N>600) {NotifyRecorder(TEXT("Enter a whole number from 1 to 600."));return;}
    auto Apply=[this,N]{
        Recorder.SetSeconds(N);
        GConfig->SetInt(TEXT("PawnWire"),TEXT("HistorySeconds"),N,GEditorPerProjectIni);
    };
    if (Recorder.Kept()>N)
        Confirm(Box.ToSharedRef(),FString::Printf(TEXT("Keep only the last %d s? Older unsaved history will be discarded."),N),Apply);
    else Apply();
}

TSharedRef<SWidget> FToolbar::CustomSettings()
{
    if (auto Pending=Confirmation.Pin()) Pending->SetContent(SNullWidget::NullWidget);
    auto Draft=MakeShared<FHistoryProfile>(Recorder.HistoryMode()==EHistory::Full);
    if (SavedProfile) *Draft=Recorder.Custom();
    auto Box=SNew(SVerticalBox);
    auto Header=SNew(SHorizontalBox);
    Box->AddSlot().AutoHeight()[Header];
    Header->AddSlot().AutoWidth().VAlign(VAlign_Center)[SNew(STextBlock).Text(Label(TEXT("Start from   ")))];
    for (bool Full:{false,true})
        Header->AddSlot().AutoWidth()[SNew(SButton).Text(Label(Full?TEXT("Full"):TEXT("Lite")))
            .OnClicked_Lambda([Draft,Full]{*Draft=FHistoryProfile(Full);return FReply::Handled();})];
    const TCHAR* Groups[]={TEXT("Player"),TEXT("World"),TEXT("State"),TEXT("Output")};
    const int32 Bounds[]={0,6,10,13,17};
    for (int32 G=0;G<4;++G)
    {
        auto Rows=SNew(SVerticalBox);
        Box->AddSlot().AutoHeight().Padding(0,3)[SNew(SExpandableArea).InitiallyCollapsed(G!=0)
            .HeaderContent()[SNew(STextBlock).Text(Label(Groups[G]))].BodyContent()[Rows]];
        for (int32 I=Bounds[G];I<Bounds[G+1];++I)
        {
            const auto& O=HistoryOptions[I];
            const FName Track(O.Track);
            auto Row=SNew(SHorizontalBox);
            Rows->AddSlot().AutoHeight().Padding(0,1)[Row];
            if (Track==TEXT("input") || Track==TEXT("peers") || Track==TEXT("anim"))
            {
                // Pair related controls without coupling their retention choices.
                for (int32 J=I;J<=I+1;++J)
                {
                    const auto& Option=HistoryOptions[J];
                    const FName Key(Option.Track);
                    const FString DefaultValue(Option.Lite);
                    Row->AddSlot().FillWidth(1)[SNew(SCheckBox)
                        .IsChecked_Lambda([Draft,Key]{return Draft->Values.FindChecked(Key)==TEXT("off") ?
                            ECheckBoxState::Unchecked : ECheckBoxState::Checked;})
                        .OnCheckStateChanged_Lambda([Draft,Key,DefaultValue](ECheckBoxState V){
                            Draft->Values.FindChecked(Key)=V==ECheckBoxState::Checked ? DefaultValue : FString(TEXT("off"));})
                        [SNew(STextBlock).Text(Label(Option.Label))]];
                }
                if (Track==TEXT("anim"))
                    Row->AddSlot().AutoWidth()[SNew(SCheckBox)
                        .IsEnabled_Lambda([Draft]{return Draft->Values.FindChecked(TEXT("fx"))!=TEXT("off");})
                        .IsChecked_Lambda([Draft]{return Draft->Values.FindChecked(TEXT("fx"))==TEXT("detailed") ?
                            ECheckBoxState::Checked : ECheckBoxState::Unchecked;})
                        .OnCheckStateChanged_Lambda([Draft](ECheckBoxState V){
                            Draft->Values.FindChecked(TEXT("fx"))=V==ECheckBoxState::Checked ? TEXT("detailed") : TEXT("standard");})
                        [SNew(STextBlock).Text(Label(TEXT("Detailed FX")))]];
                ++I;
                continue;
            }
            Row->AddSlot().FillWidth(1).VAlign(VAlign_Center)[SNew(STextBlock).Text(Label(O.Label))];
            TArray<FString> Values={TEXT("off")};
            Values.AddUnique(O.Lite);
            Values.AddUnique(O.Full);
            for (const auto& V:Values)
            {
                FString Name=V;
                if (V==TEXT("samples")) Name=TEXT("Events + samples");
                if (V==TEXT("events")) Name=TEXT("Events only");
                if (V==TEXT("tick")) Name=TEXT("Every tick");
                if (V==TEXT("edge")) Name=TEXT("On input");
                if (V==TEXT("follow")) Name=TEXT("With follow-up");
                if (V==TEXT("overlaps")) Name=TEXT("With overlaps");
                Name[0]=FChar::ToUpper(Name[0]);
                auto Frame=ChoiceFrame([Draft,Track,V]{return Draft->Values.FindChecked(Track)==V;});
                Frame->SetContent(SNew(SButton).Text(Label(Name))
                    .OnClicked_Lambda([Draft,Track,V]{Draft->Values.FindChecked(Track)=V;return FReply::Handled();}));
                Row->AddSlot().AutoWidth().Padding(1,0)[Frame];
            }
        }
    }
    Box->AddSlot().AutoHeight().Padding(0,6)[SNew(STextBlock).AutoWrapText(true)
        .Text(Label(TEXT("Input protection always on. Console and recognized password or text fields pause input. Custom fields may be missed. Physical keys are set separately.")))];
    Box->AddSlot().AutoHeight()[SNew(STextBlock).AutoWrapText(true)
        .Text_Lambda([this,Draft]{
            if (!Draft->Valid()) return Label(TEXT("Select at least one recording track to apply."));
            if (!Recorder.World.IsValid()) return Label(TEXT("Peer tracks require multiplayer Play."));
            const bool Multi=Recorder.World->GetNetMode()!=NM_Standalone;
            for (const auto& Choice:Draft->Values)
            {
                if (Choice.Value==TEXT("off")) continue;
                const bool Peer=Choice.Key==TEXT("peers") || Choice.Key==TEXT("peer_input");
                if (Multi ? Choice.Key!=TEXT("visuals") : !Peer)
                    return Label(Multi ? TEXT("Applies across PIE peers. Visual changes unavailable.") :
                        TEXT("Peer tracks unavailable in single-player."));
            }
            return Label(TEXT("No selected tracks available in this Play session."));
        })];
    auto Prompt=SNew(SBox);
    auto Footer=SNew(SHorizontalBox);
    Footer->AddSlot().AutoWidth()[SNew(SButton).Text(Label(TEXT("Cancel"))).OnClicked_Lambda([this]{
        if (auto Button=CustomButton.Pin()) Button->SetIsOpen(false);
        return FReply::Handled();})];
    Footer->AddSlot().AutoWidth()[SNew(SButton).Text(Label(TEXT("Apply Custom")))
        .IsEnabled_Lambda([this,Draft]{return !Recorder.Locked() && Draft->Valid() &&
            (Recorder.HistoryMode()!=EHistory::Custom || !Draft->Values.OrderIndependentCompareEqual(Recorder.Custom().Values));})
        .OnClicked_Lambda([this,Draft,Prompt]{
            auto Apply=[this,Draft,Original=*Draft]{
                if (!Original.Values.OrderIndependentCompareEqual(Draft->Values))
                {
                    NotifyRecorder(TEXT("Selection changed. Choose Apply Custom again."));
                    return;
                }
                Recorder.ApplyProfile(*Draft);
                SavedProfile=true;
                GConfig->SetInt(TEXT("PawnWire.Custom"),TEXT("Version"),1,GEditorPerProjectIni);
                for (const auto& O:HistoryOptions)
                    GConfig->SetString(TEXT("PawnWire.Custom"),O.Track,*Draft->Values.FindChecked(O.Track),GEditorPerProjectIni);
                GConfig->SetString(TEXT("PawnWire"),TEXT("History"),TEXT("Custom"),GEditorPerProjectIni);
            };
            if (Recorder.Kept()>0) Confirm(Prompt,TEXT("Clear unsaved history and apply Custom? Saved clips stay."),Apply);
            else Apply();
            return FReply::Handled();})];
    return SNew(SBox).WidthOverride(440).MaxDesiredHeight(520)[SNew(SVerticalBox)
        + SVerticalBox::Slot().FillHeight(1)[SNew(SScrollBox)+SScrollBox::Slot().Padding(10)[Box]]
        + SVerticalBox::Slot().AutoHeight()[Prompt]
        + SVerticalBox::Slot().AutoHeight().Padding(10,5)[Footer]];
}

TSharedRef<SWidget> FToolbar::Menu()
{

    auto List = SNew(SVerticalBox);
    auto Buttons = SNew(SHorizontalBox);
    auto Line=SNew(STextBlock).AutoWrapText(true).ColorAndOpacity_Lambda([this]{return Health;})
        .Text_Lambda([this]{return Label(Display);})
        .ToolTipText_Lambda([this]{if (Detail.IsEmpty()) Detail=Recorder.Statistics(true); return Label(Detail);});

    List->AddSlot().AutoHeight()[Line];
    List->AddSlot().AutoHeight()[SNew(SButton)
        .Visibility_Lambda([this]{return Recorder.Writer.CanRetry()?EVisibility::Visible:EVisibility::Collapsed;})
        .Text(Label(TEXT("Retry blocked saves")))
        .OnClicked_Lambda([this]{Recorder.Writer.Pump(true);return FReply::Handled();})];
    List->AddSlot().AutoHeight()[SNew(SHorizontalBox)
        .Visibility_Lambda([this]{return Recorder.Failure.IsEmpty()?EVisibility::Collapsed:EVisibility::Visible;})
        + SHorizontalBox::Slot().FillWidth(1)[SNew(STextBlock).AutoWrapText(true)
            .Text_Lambda([this]{
                FString Text=Recorder.Failure;
                if (Recorder.OlderAlerts) Text+=FString::Printf(TEXT(" (%d older alerts omitted)"),Recorder.OlderAlerts);
                return Label(Text);
            })]
        + SHorizontalBox::Slot().AutoWidth()[SNew(SButton)
            .Text_Lambda([this]{return Label(FString::Printf(TEXT("Dismiss (%d)"),Recorder.Alerts.Num()+int32(Recorder.Refusals>0)));})
            .OnClicked_Lambda([this]{Recorder.DismissWarning();return FReply::Handled();})]];
    List->AddSlot().AutoHeight()[SNew(STextBlock)
        .Visibility_Lambda([this]{return ShowStats && Recorder.Enabled()?EVisibility::Visible:EVisibility::Collapsed;})
        .Text_Lambda([this]{return Label(Stats);})];
    auto Prompt=SNew(SBox);
    Confirmation=Prompt;
    List->AddSlot().AutoHeight().Padding(0,5)[Buttons];
    for (auto M : {EHistory::Off,EHistory::Lite,EHistory::Full})
    {
        FString Name = M == EHistory::Off ? TEXT("Off") : M == EHistory::Lite ? TEXT("Lite") : TEXT("Full");
        const TCHAR* Tip = M == EHistory::Off ?
            TEXT("Stop rolling history and clear the buffer. Saved clips stay on disk.") :
            M == EHistory::Lite ?
            TEXT("Keep gameplay, input actions and diagnostics as text.\nSample movement on changes and periodically. Skip detailed visuals and overlaps.\nMultiplayer records peer movement and actions. Physical keys are optional.") :
            TEXT("Keep Lite history plus per-tick movement, more state and actor samples,\noverlaps, follow-up aim and visual changes in single-player. No video.\nMultiplayer uses the same peer sampling as Lite. Physical keys are optional.");
        auto Frame=ChoiceFrame([this,M]{return M==Recorder.HistoryMode();});
        Frame->SetContent(SNew(SButton).Text(Label(Name)).ToolTipText(Label(Tip))
            .IsEnabled_Lambda([this]{return !Recorder.Locked();})
            .OnClicked_Lambda([this,M,Name,Prompt]{
                Prompt->SetContent(SNullWidget::NullWidget);
                if (M==Recorder.HistoryMode() || Recorder.Locked()) return FReply::Handled();
                auto Apply=[this,M,Name]{
                    Recorder.SetMode(M);
                    GConfig->SetString(TEXT("PawnWire"),TEXT("History"),*Name,GEditorPerProjectIni);
                };
                if (Recorder.Kept()>0) Confirm(Prompt,TEXT("Clear unsaved history and switch to ")+Name+TEXT("? Saved clips stay."),Apply);
                else Apply();
                return FReply::Handled();}));
        Buttons->AddSlot().AutoWidth()[Frame];
    }
    auto CustomFrame=ChoiceFrame([this]{return Recorder.HistoryMode()==EHistory::Custom;});
    auto Custom=SNew(SComboButton)
        .IsEnabled_Lambda([this]{return !Recorder.Locked();})
        .OnGetMenuContent_Raw(this,&FToolbar::CustomSettings)
        .ButtonContent()[SNew(STextBlock).Text(Label(TEXT("Custom")))];
    CustomButton=Custom;
    CustomFrame->SetContent(Custom);
    Buttons->AddSlot().AutoWidth()[CustomFrame];
    auto Duration=SNew(SHorizontalBox);
    List->AddSlot().AutoHeight().Padding(0,4)[Duration];
    Duration->AddSlot().AutoWidth().VAlign(VAlign_Center)[SNew(STextBlock).Text(Label(TEXT("Keep last  ")))];
    Duration->AddSlot().AutoWidth()[SNew(SBox).WidthOverride(65)[SNew(SEditableTextBox)
        .ClearKeyboardFocusOnCommit(false)
        .SelectAllTextOnCommit(true)
        .IsEnabled_Lambda([this]{return !Recorder.Locked();})
        .Text_Lambda([this]{return Label(FString::FromInt(Recorder.Seconds()));})
        .OnTextChanged_Lambda([Prompt](const FText&){Prompt->SetContent(SNullWidget::NullWidget);})
        .ToolTipText(Label(TEXT("1 to 600 whole seconds. Press Enter to apply. Memory can limit history.")))
        .OnTextCommitted_Lambda([this](const FText& T,ETextCommit::Type How){
            if (How==ETextCommit::OnEnter) SetDuration(T.ToString());})]];
    Duration->AddSlot().AutoWidth().VAlign(VAlign_Center)[SNew(STextBlock).Text(Label(TEXT(" s    ")))];
    for (int32 N:{30,60,180,300,600})
        Duration->AddSlot().AutoWidth().Padding(1,0)[SNew(SButton).Text(Label(FString::FromInt(N)))
            .IsEnabled_Lambda([this]{return !Recorder.Locked();})
            .OnClicked_Lambda([this,N]{SetDuration(FString::FromInt(N));return FReply::Handled();})];
    Duration->AddSlot().AutoWidth().Padding(12,0)[SNew(SCheckBox)
        .IsChecked_Lambda([this]{return ShowStats?ECheckBoxState::Checked:ECheckBoxState::Unchecked;})
        .OnCheckStateChanged_Lambda([this](ECheckBoxState V){
            ShowStats=V==ECheckBoxState::Checked;
            GConfig->SetBool(TEXT("PawnWire"),TEXT("ShowStats"),ShowStats,GEditorPerProjectIni);})
        [SNew(STextBlock).Text(Label(TEXT("Show stats")))]];
    Buttons->AddSlot().AutoWidth()[SNew(SButton).Text_Lambda([this]{return Label(Recorder.bTail?TEXT("Tail +3s"):TEXT("Tail off"));})
        .ToolTipText(Label(TEXT("Tail +3s continues recording for up to 3 seconds after a rolling save.\nTail off ends the clip when you save. Stopping play ends the tail early.")))
        .OnClicked_Lambda([this]{Recorder.bTail=!Recorder.bTail;return FReply::Handled();})];
    Buttons->AddSlot().AutoWidth()[SNew(SButton).Text(Label(TEXT("Bookmark")))
        .ToolTipText(Label(TEXT("Mark this moment in the recording without saving a separate clip.")))
        .IsEnabled_Lambda([this]{return Recorder.Enabled() && Recorder.InPlay();})
        .OnClicked_Lambda([this]{AddBookmark();return FReply::Handled();})];
    Buttons->AddSlot().AutoWidth()[SNew(SButton)
        .IsEnabled_Lambda([this]{return !Recorder.Locked() || Recorder.bKeys;})
        .Text_Lambda([this]{return Label(Recorder.bKeys?TEXT("Keys on"):TEXT("Keys off"));})
        .ToolTipText_Lambda([this]{return Label(FString(TEXT("Physical keys are saved unencrypted. Custom text fields may be missed.\nEarlier inputs remain in history. Mapped actions are recorded separately."))+
            (Recorder.Protecting() && !Recorder.bKeys ? TEXT("\nThe disk copy is on. Physical keys will also be written to it.") : TEXT("")));})
        .OnClicked_Lambda([this]{
            Recorder.SetKeys(!Recorder.bKeys);
            GConfig->SetBool(TEXT("PawnWire"),TEXT("CaptureKeys"),Recorder.bKeys,GEditorPerProjectIni);
            return FReply::Handled();})];
    List->AddSlot().AutoHeight().Padding(0,4,0,0)[SNew(SCheckBox)
        // Off greys it out and keeps its state for the next mode.
        .IsEnabled_Lambda([this]{return Recorder.Copies() || Recorder.CanProtect();})
        .IsChecked_Lambda([this]{return Recorder.Protecting()?ECheckBoxState::Checked:ECheckBoxState::Unchecked;})
        .OnCheckStateChanged_Lambda([this](ECheckBoxState V){Recorder.SetProtection(V==ECheckBoxState::Checked);})
        .ToolTipText_Lambda([this]{return Label(Recorder.ProtectionNote()+TEXT("\nIf the editor ends during Play, the last seconds appear under interrupted recordings.\nOff each time the editor starts. Nothing from before you turn it on is written.\nA copy left by an interrupted Play stays until you recover or discard it.\nFolder: ")+FClipWriter::Directory());})
        [SNew(STextBlock).Text(Label(TEXT("Keep a disk copy of recent history")))]];
    List->AddSlot().AutoHeight().Padding(0,4)[SNew(SCheckBox)
        .IsEnabled_Lambda([this]{return !Recorder.Locked() && (Recorder.HistoryMode()!=EHistory::Custom || Recorder.Detailed(TEXT("adapters")));})
        .IsChecked_Lambda([this]{return Recorder.EveryTick()?ECheckBoxState::Checked:ECheckBoxState::Unchecked;})
        .OnCheckStateChanged_Lambda([this](ECheckBoxState V){Recorder.EveryTick(V==ECheckBoxState::Checked);})
        .ToolTipText(Label(TEXT("Checks selected reports every gameplay tick in Full, Full manual Record or Custom with samples.\nCan increase CPU use, shorten rolling history and cause drops. Intra-tick changes can be missed.")))
        [SNew(STextBlock).Text_Lambda([this]{return Label(TEXT("Every-tick state")+Recorder.ReportLabel());})]];
    auto Options=SNew(SVerticalBox);
    List->AddSlot().AutoHeight()[SNew(SExpandableArea)
        .InitiallyCollapsed(true).HeaderContent()[SNew(STextBlock).Text(Label(TEXT("Tick sources and seats (unchecked stays sparse)")))]
        .BodyContent()[SNew(SBox).MaxDesiredHeight(180)[SNew(SScrollBox)+SScrollBox::Slot()[Options]]]];
    auto Choice=[this,Options](FString Key,bool Seat){
        Options->AddSlot().AutoHeight()[SNew(SCheckBox)
            .IsEnabled_Lambda([this]{return !Recorder.Locked() && Recorder.EveryTick() && (Recorder.HistoryMode()!=EHistory::Custom || Recorder.Detailed(TEXT("adapters")));})
            .IsChecked_Lambda([this,Key,Seat]{return Recorder.Selected(Key,Seat)?ECheckBoxState::Checked:ECheckBoxState::Unchecked;})
            .OnCheckStateChanged_Lambda([this,Key,Seat](ECheckBoxState V){Recorder.SelectReport(Key,Seat,V==ECheckBoxState::Checked);})
            [SNew(STextBlock).Text(Label(Key))]];
    };
    for (const auto& Source:CaptureReports()) Choice(Source.Name,false);
    if (CaptureReports().IsEmpty()) Options->AddSlot().AutoHeight()[SNew(STextBlock).Text(Label(TEXT("No capture reports registered")))];
    if (Recorder.Network)
        if (auto Net=Recorder.Network())
            for (const auto& Pair:Net->Values)
            {
                FString Seat=Field(Pair.Value->AsObject(),TEXT("seat"));
                if (!Seat.IsEmpty()) Choice(Seat,true);
            }
    auto Keys=SNew(SBox);
    List->AddSlot().AutoHeight().Padding(0,8,0,2)[SNew(SExpandableArea).InitiallyCollapsed(true)
        .OnAreaExpansionChanged_Lambda([this,Keys](bool Open){if (Open) Keys->SetContent(ShortcutSettings());})
        .HeaderContent()[SNew(STextBlock).Text(Label(TEXT("PIE viewport shortcuts")))].BodyContent()[Keys]];
    auto Review=SNew(SBox);
    InterruptedBody=Review;
    List->AddSlot().AutoHeight().Padding(0,8,0,0)[SNew(SExpandableArea)
        .Visibility_Lambda([this]{
            const auto* State=Recorder.Interrupted();
            return State && (State->Items.Num() || !State->Message.IsEmpty()) ? EVisibility::Visible : EVisibility::Collapsed;})
        .InitiallyCollapsed(!bInterruptedExpanded)
        .OnAreaExpansionChanged_Lambda([this](bool Open){
            bInterruptedExpanded=Open;
            if (Open && Recorder.Interrupted()) Recorder.Interrupted()->Rescan();})
        .HeaderContent()[SNew(STextBlock).Text_Lambda([this]{
            const FString Badge=Interrupted();
            return Label(Badge.IsEmpty() ? FString(TEXT("Interrupted recordings")) : Badge);})]
        .BodyContent()[Review]];
    ShowInterrupted();
    if ((bInterruptedExpanded || bClipsExpanded) && Recorder.Interrupted()) Recorder.Interrupted()->Rescan();
    auto Body=SNew(SBox);
    ClipBody=Body;
    List->AddSlot().AutoHeight().Padding(0,8)[SNew(SExpandableArea)
        .InitiallyCollapsed(!bClipsExpanded)
        .OnAreaExpansionChanged_Lambda([this](bool Open){
            bClipsExpanded=Open;
            if (!Open) return;
            if (Recorder.Interrupted()) Recorder.Interrupted()->Rescan();
            RequestClips();})
        .HeaderContent()[SNew(STextBlock).Text(Label(TEXT("Saved clips  -  newest first, local time")))]
        .BodyContent()[Body]];
    if (bClipsExpanded) RequestClips();
    return SNew(SBox).WidthOverride(640).MaxDesiredHeight(620)[SNew(SVerticalBox)
        + SVerticalBox::Slot().AutoHeight()[Prompt]
        + SVerticalBox::Slot().FillHeight(1)[SNew(SScrollBox)+SScrollBox::Slot().Padding(12)[List]]];
}

FString FToolbar::Interrupted() const
{
    const auto* Review=Recorder.Interrupted();
    const int32 Count=Review ? Review->Items.Num() : 0;
    if (!Count) return {};
    return FString::Printf(TEXT("Check interrupted recordings (%d%s)"),Count,Count<Recovery::MaxFound?TEXT(""):TEXT("+"));
}

void FToolbar::ShowInterrupted()
{
    auto Body=InterruptedBody.Pin();
    auto* Review=Recorder.Interrupted();
    if (!Body || !Review) return;
    auto List=SNew(SVerticalBox);
    if (!Review->Items.IsEmpty())
        List->AddSlot().AutoHeight().Padding(2,6,2,4)[SNew(STextBlock).AutoWrapText(true).Text(Label(
            TEXT("These recordings stay private. Check reads the data without changing it.")))];
    // Buttons outlive a rebuild of the list, so each finds the state and its item again when it is clicked.
    auto Busy=[this]{ const auto* State=Recorder.Interrupted(); return !State || State->Busy(); };
    for (const auto& Item:Review->Items)
    {
        const FString Id=Item.Id;
        FDateTime Captured;
        FDateTime::ParseIso8601(*Item.Captured,Captured);
        const FString Stamp=FText::AsDateTime(Captured,TEXT("yyyy-MM-dd HH:mm:ss")).ToString();
        const FString Kind=Item.History ? TEXT("Recent history") : Item.FromSave ? TEXT("Saved history") : TEXT("Recording");
        const FString Title=Stamp+TEXT("    ")+Kind+TEXT("    ")+Id;
        auto Button=[Busy](const TCHAR* Text,TFunction<void()> Click){
            return SNew(SButton).Text(Label(Text))
                .IsEnabled_Lambda([Busy]{return !Busy();})
                .OnClicked_Lambda([Click]{Click();return FReply::Handled();});
        };
        auto Act=[this,Id](Recovery::EAction Action){
            if (auto* State=Recorder.Interrupted()) State->Act(Id,Action,Recorder.LibraryRevision);
        };
        auto Row=SNew(SVerticalBox);
        Row->AddSlot().AutoHeight()[SNew(SHorizontalBox)
            + SHorizontalBox::Slot().AutoWidth().VAlign(VAlign_Center)[
                SNew(STextBlock).Font(FCoreStyle::GetDefaultFontStyle("Bold",10)).Text(Label(Stamp))]
            + SHorizontalBox::Slot().AutoWidth().VAlign(VAlign_Center).Padding(12,0)[
                SNew(STextBlock).Text(Label(Kind))]
            + SHorizontalBox::Slot().FillWidth(1).VAlign(VAlign_Center).Padding(0,0,8,0)[
                SNew(STextBlock).Font(FAppStyle::GetFontStyle("SmallFont")).ColorAndOpacity(FSlateColor::UseSubduedForeground())
                .OverflowPolicy(ETextOverflowPolicy::Ellipsis).Text(Label(Id)).ToolTipText(Label(Title))]
            + SHorizontalBox::Slot().AutoWidth().VAlign(VAlign_Center)[
                Button(Item.Checked ? TEXT("Check again") : TEXT("Check"),[this,Id]{
                    if (auto* State=Recorder.Interrupted()) State->Check(Id,Recorder.LibraryRevision);
                })]];
        const bool Working=Review->Working(Id);
        if (Working || Item.Checked)
            Row->AddSlot().AutoHeight().Padding(0,4,0,0)[SNew(STextBlock).AutoWrapText(true)
                .Text(Label(Working ? FString(TEXT("Working...")) : Item.Describe()))];
        auto Buttons=SNew(SHorizontalBox);
        auto Add=[&](const TCHAR* Text,TFunction<void()> Click){
            const float Gap=Buttons->NumSlots() ? 16.f : 0.f;
            Buttons->AddSlot().AutoWidth().Padding(Gap,0,0,0)[Button(Text,MoveTemp(Click))];
        };
        if (Item.Offers(Recovery::EAction::Recover)) Add(TEXT("Recover"),[Act]{Act(Recovery::EAction::Recover);});
        if (Item.Offers(Recovery::EAction::Finish))
            Add(Item.Outcome.State==Recovery::EState::Published ? TEXT("Finish cleanup") : TEXT("Finish save"),
                [Act]{Act(Recovery::EAction::Finish);});
        const bool Unproven=Item.Outcome.State==Recovery::EState::Unproven && !Item.Outcome.Revoked;
        if (Item.Offers(Recovery::EAction::Discard)) Add(TEXT("Discard"),[Title,Unproven,Act]{
            const auto Prompt=Label(TEXT("Permanently discard this interrupted recording?\n\n")+Title+
                (Unproven ? TEXT("\n\nIts data could not be verified and cannot be recovered.") : TEXT(""))+
                TEXT("\n\nIts recorded data is deleted from disk. This cannot be undone."));
            if (FMessageDialog::Open(EAppMsgType::YesNo,EAppReturnType::No,Prompt,
                    Label(TEXT("Discard interrupted recording")))==EAppReturnType::Yes) Act(Recovery::EAction::Discard);
        });
        if (Buttons->NumSlots()) Row->AddSlot().AutoHeight().Padding(0,7,0,0)[Buttons];
        List->AddSlot().AutoHeight().Padding(0,4,0,0)[
            SNew(SBorder).BorderImage(FAppStyle::GetBrush("WhiteBrush")).BorderBackgroundColor(FStyleColors::Recessed)
            .Padding(10,7)[Row]];
    }
    if (!Review->Message.IsEmpty())
        List->AddSlot().AutoHeight().Padding(2,6)[SNew(STextBlock).AutoWrapText(true).Text(Label(Review->Message))];
    Body->SetContent(List);
}

void FToolbar::RequestClips()
{
    auto Body=ClipBody.Pin();
    if (!Body) return;
    Body->SetContent(SNew(STextBlock).Text(Label(TEXT("Loading saved clips..."))));
    if (Scan.IsValid()) return;
    ScanRevision=Recorder.LibraryRevision;
    Scan=Async(EAsyncExecution::ThreadPool,[]{return FRecorder::ReadLibrary();});
}

void FToolbar::FinishScan()
{
    if (!Scan.IsValid() || !Scan.IsReady()) return;
    auto Items=Scan.Get();
    Scan=TFuture<TArray<FReceipt>>();
    auto Body=ClipBody.Pin();
    if (!Body || !bClipsExpanded) return;
    if (ScanRevision!=Recorder.LibraryRevision) { RequestClips(); return; }
    Recorder.Library=MoveTemp(Items);
    Body->SetContent(ClipControls());
}

TSharedRef<SWidget> FToolbar::ClipControls()
{
    auto Clips=SNew(SVerticalBox);
    Notice.Reset();
    if (!Recorder.Removing.IsEmpty() || Recorder.Library.IsEmpty())
        Clips->AddSlot().AutoHeight()[SNew(STextBlock).Text(Label(Recorder.Removing.IsEmpty() ?
            TEXT("No clips saved for this project.") : TEXT("Removing clips. Reopen after the notification.")))];
    else
    {
        auto Rows=SNew(SClipRows,Recorder.Library);
        Rows->Access=[this](const FString& Id){
            const auto* Item=Recorder.Library.FindByPredicate([&](const FReceipt& R){return R.Id==Id;});
            return Item ? Item->Access : EClipAccess::Private;
        };
        Rows->RemoveSelected=[this,View=&Rows.Get()]{
            const auto Ids=View->Selected;
            if (Ids.IsEmpty()) return FReply::Handled();
            FString What=Ids.Num()==1 ? TEXT("clip ")+*Ids.CreateConstIterator() :
                FString::Printf(TEXT("all %d selected clips"),Ids.Num());
            auto Prompt=Label(TEXT("Permanently remove ")+What+
                TEXT(" from disk?\n\nThis deletes recorded data, notes and sharing permissions.\nThis cannot be undone."));
            if (FMessageDialog::Open(EAppMsgType::YesNo,EAppReturnType::No,Prompt,Label(TEXT("Remove saved clips")))==EAppReturnType::Yes)
            {
                Previous.Reset();
                Recorder.RemoveClips(Ids);
                FSlateApplication::Get().DismissAllMenus();
            }
            return FReply::Handled();
        };
        Clips->AddSlot().AutoHeight().Padding(2,6)[SNew(STextBlock).AutoWrapText(true).Text(Label(
            TEXT("Click or drag to select. Shift-click extends. Ctrl+C shares and copies. Del removes.")))];
        Clips->AddSlot().AutoHeight()[SNew(SHorizontalBox)
            + SHorizontalBox::Slot().AutoWidth()[SNew(SButton).Text(Label(TEXT("Select all")))
                .OnClicked_Lambda([Rows]{Rows->All(true);return FReply::Handled().SetUserFocus(Rows);})]
            + SHorizontalBox::Slot().AutoWidth().Padding(6,0,0,0)[SNew(SButton).Text(Label(TEXT("Clear")))
                .OnClicked_Lambda([Rows]{Rows->All(false);return FReply::Handled();})]
            + SHorizontalBox::Slot().FillWidth(1).HAlign(HAlign_Right)[SNew(SButton)
                .Text_Lambda([Rows]{return Label(FString::Printf(TEXT("Remove (%d)"),Rows->Selected.Num()));})
                .IsEnabled_Lambda([Rows]{return !Rows->Selected.IsEmpty();})
                .OnClicked_Lambda([Rows]{return Rows->RemoveSelected();})]];
        Clips->AddSlot().AutoHeight().Padding(0,5)[SNew(SBox).MaxDesiredHeight(216)[
            SNew(SScrollBox)+SScrollBox::Slot()[Rows]]];
        const TWeakPtr<SClipRows> WeakRows = Rows;
        auto SelectedClip = [this,WeakRows]() -> const FReceipt* {
            auto ListRows = WeakRows.Pin();
            if (!ListRows || ListRows->Selected.Num()!=1) return nullptr;
            const auto& Id = *ListRows->Selected.CreateConstIterator();
            return Recorder.Library.FindByPredicate([&](const FReceipt& R){return R.Id==Id;});
        };
        auto Single=[SelectedClip]{return SelectedClip()!=nullptr;};
        auto Note=SNew(SEditableTextBox).IsEnabled_Lambda(Single).HintText(Label(TEXT("Optional note")));
        auto Exclude=SNew(SEditableTextBox).IsEnabled_Lambda(Single).HintText(Label(TEXT("Exclude tracks")));
        Rows->Changed=[this,Note,Exclude,SelectedClip]{
            Notice.Reset();
            const auto* Item=SelectedClip();
            Note->SetText(Label(Item && Item->bPolicyReadable ? Item->Note : FString()));
            Exclude->SetText(Label(Item && Item->bPolicyReadable ? Item->Exclusions : FString(TEXT("diagnostics"))));
            if (Item && !Item->bPolicyReadable) Notice=TEXT("Sharing settings unreadable. Check exclusions before sharing again.");
        };
        Clips->AddSlot().AutoHeight().Padding(2,4)[SNew(STextBlock).Font(FCoreStyle::GetDefaultFontStyle("Bold",10))
            .Text(Label(TEXT("Sharing")))];
        Clips->AddSlot().AutoHeight().Padding(2,0,2,6)[SNew(STextBlock).AutoWrapText(true).Text(Label(
            TEXT("Copy command grants local CLI access. Withdraw keeps the clip and settings. Restore grants access again with the displayed exclusions.")))];
        Clips->AddSlot().AutoHeight()[SNew(SHorizontalBox)
            + SHorizontalBox::Slot().FillWidth(1).Padding(0,0,6,0)[Note]
            + SHorizontalBox::Slot().FillWidth(1)[Exclude]];
        auto Grant=[this,SelectedClip,Note,Exclude](bool bCopy){
            const auto* Item=SelectedClip();
            if (!Item) return FReply::Handled();
            if (Recorder.Share(Item->Id,true,Note->GetText().ToString(),Exclude->GetText().ToString()))
            {
                Notice = bCopy ? Item->ShowCommand() : FString(TEXT("Access restored"));
                if (bCopy) FPlatformApplicationMisc::ClipboardCopy(*Notice);
            }
            else Notice = TEXT("Share failed. Check exclusions and note length (512 max). A previous grant may still be active.");
            return FReply::Handled();
        };
        Rows->CopyCommand=[Grant]{return Grant(true);};
        Clips->AddSlot().AutoHeight().Padding(0,6)[SNew(SHorizontalBox)
            + SHorizontalBox::Slot().AutoWidth().Padding(0,0,6,0)[SNew(SButton).Text(Label(TEXT("Copy command"))).IsEnabled_Lambda(Single)
                .OnClicked_Lambda([Rows]{return Rows->CopyCommand();})]
            + SHorizontalBox::Slot().AutoWidth()[SNew(SButton)
                .Text_Lambda([SelectedClip]{
                    const auto* Item=SelectedClip();
                    return Label(Item && Item->Access==EClipAccess::Withdrawn ? TEXT("Restore access") : TEXT("Withdraw"));
                })
                .IsEnabled_Lambda([SelectedClip]{
                    const auto* Item=SelectedClip();
                    return Item && (Item->Access==EClipAccess::Shared ||
                        (Item->Access==EClipAccess::Withdrawn && Item->bPolicyReadable));
                })
                .OnClicked_Lambda([this,SelectedClip,Grant]{
                    const auto* Item=SelectedClip();
                    if (!Item) return FReply::Handled();
                    if (Item->Access==EClipAccess::Withdrawn) return Grant(false);
                    Notice = Recorder.Share(Item->Id,false,TEXT(""),TEXT("")) ?
                        TEXT("Access withdrawn") : TEXT("Withdrawal failed");
                    return FReply::Handled();})]];
        Clips->AddSlot().AutoHeight().Padding(2,0,2,4)[SNew(STextBlock).AutoWrapText(true)
            .Visibility_Lambda([this]{return Notice.IsEmpty() ? EVisibility::Collapsed : EVisibility::Visible;})
            .Text_Lambda([this]{return Label(Notice);})];
        Clips->AddSlot().AutoHeight()[SNew(STextBlock).AutoWrapText(true).Text_Lambda([SelectedClip]{
            const auto* Item=SelectedClip();
            return Label(Item ? TEXT("ID  ")+Item->Id+TEXT("\n")+Item->Details : TEXT("Select one clip for details and sharing."));})];
    }
    return Clips;
}
}
