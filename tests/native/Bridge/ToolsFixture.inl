// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Included only in the test host. A small menu in each client's window, for the tools which act on one seat
// while another player keeps the focus. The menus are built by MenuFixture.inl's helpers.
struct FToolsMenu
{
    TWeakObjectPtr<UPawnWireMenuWidget> Menu;
    TWeakObjectPtr<UEditableTextBox> Chat;
    TWeakObjectPtr<UButton> Ready;
    TWeakObjectPtr<UWorld> World;
};
static TMap<FString,FToolsMenu> GTools;    // By seat, such as @c1.

#if UE_WITH_IRIS
#include "Iris/ReplicationSystem/ObjectReplicationBridge.h"
#include "Iris/ReplicationSystem/ReplicationSystem.h"
#endif
#include "Engine/TargetPoint.h"
#include "GameFramework/GameStateBase.h"
#include "GameFramework/PlayerState.h"
#include "GameFramework/WorldSettings.h"

static void ToolsType(const FString& Text)
{
    for(const TCHAR C:Text)
        FSlateApplication::Get().ProcessKeyCharEvent(FCharacterEvent(C,FModifierKeysState(),0,false));
}

TSharedPtr<FJsonObject> PawnWireToolsCommand(UWorld* Seat,const TSharedPtr<FJsonObject>& Q,const FString& Command)
{
    auto R=MakeShared<FJsonObject>();
    auto Done=[&](const FString& Status){ R->SetStringField(TEXT("status"),Status); return R; };
    const FString Label=Q->GetStringField(TEXT("peer"));
    auto* PC=Seat ? Seat->GetFirstPlayerController() : nullptr;
    if(!Seat || (!PC && Command!=TEXT("tools_iris"))) return Done(TEXT("no_player"));
    auto& App=FSlateApplication::Get();
    if(Command==TEXT("tools_menu"))
    {
        FToolsMenu& Made=GTools.FindOrAdd(Label);
        if(Made.Menu.IsValid()) Made.Menu->RemoveFromParent();
        auto* Menu=CreateWidget<UPawnWireMenuWidget>(PC,UPawnWireMenuWidget::StaticClass());
        auto* Column=MenuPart<UVerticalBox>(Menu,nullptr);
        Menu->WidgetTree->RootWidget=Column;
        MenuText(Menu,Column,TEXT("Lobby ")+Label);
        auto* Chat=MenuPart<UEditableTextBox>(Menu,MenuSized(Menu,Column,220),TEXT("Chat"));
        auto* Ready=MenuButton(Menu,PC,MenuSized(Menu,Column,220),TEXT("ReadyButton"),TEXT("Ready"),TEXT("ready:")+Label);
        Menu->AddToViewport(10);
        Made={Menu,Chat,Ready,Seat};
        return Done(TEXT("ok"));
    }
    // The handle each machine holds for the actors which a comparison would name, under Iris.
    if(Command==TEXT("tools_iris"))
    {
        auto* Driver=Seat->GetNetDriver();
        if(!Driver || !Driver->IsUsingIrisReplication()) return Done(TEXT("not_iris"));
#if UE_WITH_IRIS
        FString Spawn;
        Q->TryGetStringField(TEXT("spawn"),Spawn);    // PWIrisSpawned on the server, PWIrisLocal on a client.
        // A new pawn for one player, as after a death.
        if(Spawn==TEXT("respawn"))
        {
            auto* Mode=Seat->GetAuthGameMode();
            int32 Player=0;
            Q->TryGetNumberField(TEXT("player"),Player);
            for(auto It=Seat->GetPlayerControllerIterator();It;++It)
            {
                APlayerController* Owner=It->Get();
                if(!Mode || !Owner || !Owner->PlayerState || Owner->PlayerState->GetPlayerId()!=Player || !Owner->GetPawn())
                    continue;
                APawn* Old=Owner->GetPawn();
                Owner->UnPossess();
                Old->Destroy();
                Mode->RestartPlayer(Owner);
                return Done(Owner->GetPawn() ? TEXT("ok") : TEXT("no_pawn"));
            }
            return Done(TEXT("no_player"));
        }
        if(!Spawn.IsEmpty())
        {
            // A class which the level does not already hold, so that a path can name the actor by it.
            auto* Made=Seat->SpawnActor<ATargetPoint>(FVector(0,0,600),FRotator::ZeroRotator);
            Made->Tags.Add(FName(*Spawn));
            if(Spawn==TEXT("PWIrisSpawned")) { Made->bAlwaysRelevant=true; Made->SetReplicates(true); }
            return Done(TEXT("ok"));
        }
        auto* System=Driver->GetReplicationSystem();
        auto* Bridge=System ? System->GetReplicationBridge() : nullptr;
        if(!Bridge) return Done(TEXT("no_bridge"));
        TArray<TSharedPtr<FJsonValue>> Rows;
        for(TActorIterator<AActor> It(Seat);It;++It)
        {
            // Tags saved with the level or set on this machine. A replicated spawn brings none along.
            FString Key;
            for(const FName Tag:It->Tags) if(Tag.ToString().StartsWith(TEXT("PWIris"))) Key=Tag.ToString();
            if(!Key.IsEmpty()) {}
            else if(const auto* P=Cast<APawn>(*It)) Key=P->GetPlayerState() ?
                FString::Printf(TEXT("pawn %d"),P->GetPlayerState()->GetPlayerId()) : FString();
            else if(const auto* PS=Cast<APlayerState>(*It)) Key=FString::Printf(TEXT("state %d"),PS->GetPlayerId());
            else if(It->IsA<AGameStateBase>()) Key=TEXT("game state");
            else if(It->IsA<AWorldSettings>()) Key=TEXT("world settings");
            else if(It->IsA<ATargetPoint>()) Key=TEXT("PWIrisSpawned");
            if(Key.IsEmpty()) continue;
            const auto Handle=Bridge->GetReplicatedRefHandle(*It);
            auto Row=MakeShared<FJsonObject>();
            Row->SetStringField(TEXT("key"),Key);
            Row->SetStringField(TEXT("name"),It->GetName());
            Row->SetBoolField(TEXT("valid"),Handle.IsValid());
            Row->SetBoolField(TEXT("complete"),Handle.IsCompleteHandle());
            Row->SetStringField(TEXT("id"),Handle.IsValid() ? FString::Printf(TEXT("%llu"),Handle.GetId()) : FString());
            Rows.Add(MakeShared<FJsonValueObject>(Row));
        }
        R->SetArrayField(TEXT("actors"),Rows);
        return Done(TEXT("ok"));
#else
        return Done(TEXT("no_iris"));
#endif
    }
    FToolsMenu* Menu=GTools.Find(Label);
    if(!Menu || !Menu->Chat.IsValid() || Menu->World.Get()!=Seat) return Done(TEXT("no_menu"));
    // As a person at this window would: take the focus, then type.
    if(Command==TEXT("tools_focus"))
    {
        App.SetUserFocus(0,Menu->Chat->TakeWidget());
        FString Text;
        if(Q->TryGetStringField(TEXT("text"),Text)) ToolsType(Text);
        return Done(TEXT("ok"));
    }
    // Stop typing: the focus goes back to this window's game.
    if(Command==TEXT("tools_blur"))
    {
        App.SetUserFocus(0,Seat->GetGameViewport()->GetGameViewportWidget());
        return Done(TEXT("ok"));
    }
    // Typed into whatever holds the focus now, wherever that is.
    if(Command==TEXT("tools_keys"))
    {
        ToolsType(Q->GetStringField(TEXT("text")));
        return Done(TEXT("ok"));
    }
    if(Command==TEXT("tools_state"))
    {
        const auto Chat=Menu->Chat->TakeWidget();
        const auto View=Seat->GetGameViewport()->GetGameViewportWidget();
        R->SetStringField(TEXT("text"),Menu->Chat->GetText().ToString());
        R->SetBoolField(TEXT("focused"),Chat->HasUserFocus(0).IsSet() || Chat->HasUserFocusedDescendants(0));
        R->SetBoolField(TEXT("captured"),View && View->HasMouseCapture());
        R->SetStringField(TEXT("log"),FString::Join(GMenuLog,TEXT(",")));
        return Done(TEXT("ok"));
    }
    // What a menu action on this window would do while another window holds the focus: a click, then typing,
    // with the focus given back.
    if(Command==TEXT("tools_probe"))
    {
        auto* View=Seat->GetGameViewport();
        const auto Window=View ? View->GetWindow() : nullptr;
        if(!Window) return Done(TEXT("no_window"));
        const auto Button=Menu->Ready->TakeWidget();
        const FVector2D Point=Button->GetCachedGeometry().GetRenderBoundingRect().GetCenter();
        const TArray<TSharedRef<SWindow>> Own{Window.ToSharedRef()};
        const FWidgetPath Path=App.LocateWindowUnderMouse(Point,Own);
        const FWidgetPath Any=App.LocateWindowUnderMouse(Point,App.GetInteractiveTopLevelWindows());
        R->SetBoolField(TEXT("own_window_hit"),Path.IsValid() && Path.ContainsWidget(&Button.Get()));
        R->SetBoolField(TEXT("any_window_hit"),Any.IsValid() && Any.ContainsWidget(&Button.Get()));
        R->SetNumberField(TEXT("x"),Point.X);
        R->SetNumberField(TEXT("y"),Point.Y);
        if(!Path.IsValid() || !Path.ContainsWidget(&Button.Get())) return Done(TEXT("not_hit"));
        const auto Previous=App.GetUserFocusedWidget(0);
        TSet<FKey> Down{EKeys::LeftMouseButton}, Up;
        App.RoutePointerMoveEvent(Path,FPointerEvent(0,Point,App.GetCursorPos(),Up,EKeys::Invalid,0,{}),false);
        App.RoutePointerDownEvent(Path,FPointerEvent(0,Point,Point,Down,EKeys::LeftMouseButton,0,{}));
        App.RoutePointerUpEvent(Path,FPointerEvent(0,Point,Point,Up,EKeys::LeftMouseButton,0,{}));
        App.SetUserFocus(0,Menu->Chat->TakeWidget());
        const bool Took=Menu->Chat->TakeWidget()->HasUserFocusedDescendants(0) ||
            Menu->Chat->TakeWidget()->HasUserFocus(0).IsSet();
        if(Took) ToolsType(Q->GetStringField(TEXT("text")));
        if(Previous) App.SetUserFocus(0,Previous); else App.ClearUserFocus(0);
        R->SetBoolField(TEXT("took_focus"),Took);
        R->SetBoolField(TEXT("focus_restored"),App.GetUserFocusedWidget(0)==Previous);
        return Done(TEXT("ok"));
    }
    return Done(TEXT("unknown_command"));
}
