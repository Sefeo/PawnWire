// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// What a single-player clip holds when the player changes between a Character and another pawn.
// No live access: tests/recorder_pawns.py starts the game on one profile and reads the clips afterwards.
// The player begins as the level's own pawn, takes the other kind for a while and then returns.
// Included inside the namespace, so step out of it for the engine's headers.
}
#include "GameFramework/DefaultPawn.h"
#include "Widgets/Input/SEditableTextBox.h"
namespace PawnWire
{

void FRecorder::PawnTrial()
{
    auto& R=*this;
    static FRegistrations Fixtures;
    static int32 Stage=0, Reports=0, Facts=0;
    static double Since=0;
    static TWeakObjectPtr<APawn> First, Second;
    static TSharedPtr<SEditableTextBox> Secret;

    UWorld* TrialWorld=GEngine && GEngine->GameViewport ? GEngine->GameViewport->GetWorld() : nullptr;
    auto* PC=TrialWorld ? TrialWorld->GetFirstPlayerController() : nullptr;
    if (!PC || !R.InPlay() || (!Stage && !PC->GetPawn())) return;
    const double Now=FPlatformTime::Seconds();
    auto Next=[&](const TCHAR* Phase,const APawn* Pawn){
        UE_LOG(LogTemp,Display,TEXT("PW_PAWN_PHASE %s %.6f %s"),Phase,TrialWorld->GetTimeSeconds(),*GetNameSafe(Pawn));
        Since=Now;
        ++Stage;
    };
    if (Stage==0)
    {
        // Every read gives another number, so every sample becomes a row.
        auto Name=[](const UWorld& W,int32 Read){
            auto* Controller=W.GetFirstPlayerController();
            auto D=MakeShared<FJsonObject>();
            D->SetStringField(TEXT("name"),GetNameSafe(Controller ? Controller->GetPawn() : nullptr));
            D->SetNumberField(TEXT("read"),Read);
            return D;
        };
        Fixtures.AddCaptureReport(TEXT("test.pawn"),[Name](const AActor& A){ return Name(*A.GetWorld(),++Reports); },
            TEXT("Pawn"),[](const UWorld& W,bool&)->const AActor* {
                auto* Controller=W.GetFirstPlayerController();
                return Controller ? Controller->GetPawn() : nullptr;
            });
        FCapability Fact;
        Fact.Name=TEXT("test.body");
        Fact.Kind=TEXT("fact");
        Fact.Meaning=TEXT("The pawn the player drives");
        Fact.Fields=TEXT("name:string,read:number");
        Fact.bRecordLocal=true;
        Fact.Query=[Name](UWorld& W,const FFields&)->FFields { return Name(W,++Facts); };
        Fixtures.Add(MoveTemp(Fact));
        First=PC->GetPawn();
        R.Toggle();
        Next(TEXT("first"),First.Get());
    }
    else if (Stage==1 && Now-Since>1.5)
    {
        FActorSpawnParameters Spawn;
        Spawn.SpawnCollisionHandlingOverride=ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
        UClass* Other=First->IsA<ACharacter>() ? ADefaultPawn::StaticClass() : ACharacter::StaticClass();
        Second=TrialWorld->SpawnActor<APawn>(Other,First->GetActorLocation()+FVector(0,0,300),FRotator::ZeroRotator,Spawn);
        PC->Possess(Second.Get());
        Next(TEXT("second"),Second.Get());
    }
    else if (Stage==2 && Now-Since>1.5)
    {
        Secret=SNew(SEditableTextBox).IsPassword(true);
        GEngine->GameViewport->AddViewportWidgetContent(Secret.ToSharedRef());
        FSlateApplication::Get().SetKeyboardFocus(Secret,EFocusCause::SetDirectly);
        Next(PrivateInput() ? TEXT("private") : TEXT("not_private"),Second.Get());
    }
    else if (Stage==3 && Now-Since>1.5)
    {
        GEngine->GameViewport->RemoveViewportWidgetContent(Secret.ToSharedRef());
        Secret.Reset();
        FSlateApplication::Get().SetAllUserFocusToGameViewport();
        PC->Possess(First.Get());
        Next(PrivateInput() ? TEXT("still_private") : TEXT("return"),First.Get());
    }
    else if (Stage==4 && Now-Since>1.5)
    {
        R.Toggle();
        Next(TEXT("stop"),First.Get());
    }
    else if (Stage==5 && !R.Pending)
    {
        UE_LOG(LogTemp,Display,TEXT("PW_PAWN_CLIP %s"),*R.LastId);
        // The same pawns with no adapter installed.
        Fixtures.Reset();
        R.Toggle();
        Next(TEXT("bare"),First.Get());
    }
    else if (Stage==6 && Now-Since>1.) { PC->Possess(Second.Get()); Next(TEXT("bare_second"),Second.Get()); }
    else if (Stage==7 && Now-Since>1.) { R.Toggle(); Next(TEXT("bare_stop"),Second.Get()); }
    else if (Stage==8 && !R.Pending)
    {
        UE_LOG(LogTemp,Display,TEXT("PW_PAWN_BARE %s"),*R.LastId);
        PC->Possess(First.Get());
        ++Stage;
    }
    else if (Stage==9 && Now-Since>1.5)
    {
        R.Save();
        ++Stage;
    }
    else if (Stage==10 && !R.Pending)
    {
        UE_LOG(LogTemp,Display,TEXT("PW_PAWN_HISTORY %s"),*R.LastId);
        // Three 30 s windows through the same sealed history. Only the front cut changes ownership.
        auto Car=MakeShared<FChunk>();
        Car->Possession=2;
        Car->Generic=true;
        Car->Start=1;
        Car->End=3;
        auto& Gas=Car->Rows.AddDefaulted_GetRef();
        Gas.Time=1.5;
        Gas.Track=TEXT("actions");
        Gas.Kind=TEXT("value");
        Gas.Action=TEXT("IA_Throttle");
        Gas.Position.X=1;
        Gas.Seq=1;
        auto Walker=MakeShared<FChunk>();
        Walker->Possession=3;
        Walker->Start=3;
        Walker->End=6;
        auto& Step=Walker->Rows.AddDefaulted_GetRef();
        Step.Time=4;
        Step.Track=TEXT("motion");
        Step.Kind=TEXT("sample");
        Step.Seq=2;
        for (int32 Cut=1; Cut<=3; ++Cut)
        {
            auto Clip=NewClip(Cut);
            Clip->Press=Clip->Mark=Cut+30;
            Clip->bAfterPlay=true;
            UE_LOG(LogTemp,Display,TEXT("PW_PAWN_CUT %d %s"),Cut,*Clip->Id);
            if (Writer.WriteHistory(Clip,{Car,Walker},Clip->Press)) Complete(Clip,Clip->Press);
            else { --Pending; UE_LOG(LogTemp,Error,TEXT("Pawn trial save failed")); }
        }
        ++Stage;
    }
    else if (Stage==11 && !R.Pending)
    {
        ++Stage;
        FPlatformMisc::RequestExit(false);
    }
}
