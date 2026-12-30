// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Included in FPawnWireBridgeModule. Reads and pictures of one player's window in multiplayer. A request names
// the seat for itself only: each seat has its own handles and widget ids, so the default target, a watch and
// another seat's handles stay as they were, also when the request fails.
    struct FSeatTools
    {
        TWeakObjectPtr<UWorld> World;    // The handles and ids belong to this world.
        FLiveReads Reads;
        FLiveUI UI;
    };
    TMap<FString,FSeatTools> SeatTools;

    static bool SeatOp(const FObject& Q,const FString& Op)
    {
        if (!Q->HasField(TEXT("peer"))) return false;
        if (Op==TEXT("shot")) return true;
        const FString Query=Field(Q,TEXT("query"));
        return Op==TEXT("read") && (Query==TEXT("inspect") || Query==TEXT("nearby") || Query==TEXT("ui") ||
            Query==TEXT("hud"));
    }

    // Keyboard focus is shared by all windows. A text box in another player's window does not make this player's
    // window private. One in this window does, and so does one outside every game window, such as an editor field.
    static bool SeatPrivate(UWorld& Current)
    {
        if (!PrivateField(&Current)) return false;
        const auto* Own=Current.GetGameViewport();
        if (Own && Own->ViewportConsole && Own->ViewportConsole->ConsoleActive()) return true;
        auto& Slate=FSlateApplication::Get();
        const auto Focus=Slate.GetKeyboardFocusedWidget();
        FWidgetPath Path;
        if (!Focus || !Slate.GeneratePathToWidgetUnchecked(Focus.ToSharedRef(),Path)) return true;
        for (const auto& Context:GEngine->GetWorldContexts())
        {
            const UGameViewportClient* Other=Context.GameViewport;
            if (Context.WorldType==EWorldType::PIE && Context.World()!=&Current && Other && Other!=Own &&
                Other->GetGameViewportWidget() && Path.ContainsWidget(Other->GetGameViewportWidget().Get()))
                return false;
        }
        return true;
    }

    FObject SeatTool(const FObject& Q,const FString& Op)
    {
        const auto* Node=Peers.Find(Field(Q,TEXT("peer")));
        if (!Node) return Status(TEXT("unknown_peer"));
        UWorld* Current=Node->World.Get();
        if (!Current) return Status(TEXT("no_play_world"));
        // A dedicated server has no player, and so no window to look at.
        APlayerController* PC=Node->Controller.Get();
        if (!PC) return Status(TEXT("no_player"));
        auto* View=Current->GetGameViewport();
        if (!View || !View->Viewport) return Status(TEXT("no_viewport"));
        FSeatTools& Tools=SeatTools.FindOrAdd(Node->Seat);
        if (Tools.World.Get()!=Current)
        {
            Tools={};
            Tools.World=Current;
            Tools.UI.OwnWindow=true;
        }
        FObject R;
        const bool Private=SeatPrivate(*Current);
        if (Op==TEXT("shot")) R=Private ? Status(TEXT("private_input")) : Shot(Q,View,Current);
        else
        {
            const FString Query=Field(Q,TEXT("query"));
            if (Query==TEXT("nearby")) R=Tools.Reads.Nearby(Q,PC);
            else if (Query==TEXT("inspect")) R=InspectSubject(Q,*Current,PC,Tools.Reads,Private);
            else if (Query==TEXT("ui")) R=Tools.UI.List(View,Private);
            else R=Private ? Status(TEXT("private_input")) : FLiveUI::Labels(View);
        }
        R->SetStringField(TEXT("peer"),Node->Seat);
        R->SetStringField(TEXT("WorldId"),Node->Id);
        R->SetNumberField(TEXT("tick"),Node->Tick);
        return R;
    }

    // One viewport picture. It is encoded on another thread and answers with its receipt.
    FObject Shot(const FObject& Q,UGameViewportClient* View,UWorld* Current)
    {
        if (Lab || CaptureJob.IsValid()) return Status(TEXT("capture_busy"));
        const FString Id = Field(Q,TEXT("id")).ToLower();
        if (!Id.IsEmpty())
        {
            FGuid Guid;
            if (Id.Len()!=32 || !FGuid::ParseExact(Id,EGuidFormats::Digits,Guid)) return Status(TEXT("invalid_id"));
            if (Receipts.Contains(Id) || Retired.Contains(Id)) return Status(TEXT("id_conflict"));
        }
        auto Result = FLiveCapture::Capture(View,Q,&CaptureJob);
        if (CaptureJob.IsValid())
        {
            // Older clients expect a single final response.
            AwaitingCapture = Id.IsEmpty();
            if (!AwaitingCapture)
            {
                CaptureId = Id;
                Result = Status(TEXT("running"));
                Result->SetStringField(TEXT("id"),Id);
                Remember(Q,Id,Result);
            }
        }
        return Result;
    }
