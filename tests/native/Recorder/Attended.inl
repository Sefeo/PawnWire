// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Test-host only. A person plays in a visible editor started with -PawnWireAttended, and files in the
// project's Saved folder switch on the two things which a person cannot easily do by hand:
// attend.password shows a password box in the game view while it exists, and attend.fail makes the next
// recording on disk fail. Nothing else of the recorder is driven.
static void TickAttended(FRecorder& Recorder)
{
    static TSharedPtr<SWidget> Panel;
    static TWeakObjectPtr<UGameViewportClient> Shown;
    const FString Saved=FPaths::ProjectSavedDir();
    const FString Fail=Saved/TEXT("attend.fail");
    if(FPaths::FileExists(Fail) && IFileManager::Get().Delete(*Fail))
    {
        Recorder.Test(TEXT("attend_fail"));
        UE_LOG(LogTemp,Display,TEXT("PW_ATTEND the next recording will fail"));
    }

    UWorld* World=GEditor ? GEditor->PlayWorld.Get() : nullptr;
    auto* View=World ? World->GetGameViewport() : nullptr;
    const bool Wanted=View && View->GetGameViewportWidget() && FPaths::FileExists(Saved/TEXT("attend.password"));
    if(Panel && (!Wanted || Shown.Get()!=View))
    {
        if(Shown.IsValid())
        {
            Shown->RemoveViewportWidgetContent(Panel.ToSharedRef());
            FSlateApplication::Get().SetUserFocus(0,Shown->GetGameViewportWidget(),EFocusCause::SetDirectly);
        }
        Panel.Reset();
        UE_LOG(LogTemp,Display,TEXT("PW_ATTEND password box off"));
    }
    else if(!Panel && Wanted)
    {
        TSharedPtr<SEditableTextBox> Box;
        Panel=SNew(SBox).HAlign(HAlign_Center).VAlign(VAlign_Center)
        [
            SNew(SBox).WidthOverride(360)
            [
                SAssignNew(Box,SEditableTextBox).IsPassword(true).HintText(FText::FromString(TEXT("Type a made-up word")))
            ]
        ];
        Shown=View;
        View->AddViewportWidgetContent(Panel.ToSharedRef());
        FSlateApplication::Get().SetKeyboardFocus(Box,EFocusCause::SetDirectly);
        UE_LOG(LogTemp,Display,TEXT("PW_ATTEND password box on"));
    }
}
