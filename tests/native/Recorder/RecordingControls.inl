// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0

// A friend of FRecorder, for checks which seal, evict and save without a game.
struct FRecorderTrial
{
    // A report as a game writes it: small, nested and different on every row.
    static FData Report(int I)
    {
        auto Fields=MakeShared<FJsonObject>();
        Fields->SetNumberField(TEXT("frame"),I);
        Fields->SetNumberField(TEXT("seconds"),I*(1./300));
        Fields->SetStringField(TEXT("label"),TEXT("dense"));
        auto Detail=MakeShared<FJsonObject>();
        Detail->SetStringField(TEXT("name"),TEXT("test.report"));
        Detail->SetStringField(TEXT("peer"),TEXT("@c1"));
        Detail->SetStringField(TEXT("pawn"),TEXT("BP_ThirdPersonCharacter_C_0"));
        Detail->SetNumberField(TEXT("through_tick"),I);
        Detail->SetObjectField(TEXT("fields"),Fields);
        return Detail;
    }

    // 2 s of a busy game at 300 rows a second, with the same rows on every call. A third of them carry a report.
    static void Dense(FRecorder& R,double Start,double Span=2.)
    {
        for (int I=0; I<600; ++I)
        {
            auto E=R.Make(I%3==0 ? TEXT("adapters") : I%3==1 ? TEXT("peers") : TEXT("motion"),
                I%3==0 ? TEXT("snapshot") : TEXT("sample"),TEXT("tick_end"));
            E.Time=Start+I*(Span/600);
            E.Position=FVector(I,2*I,90);
            if (I%3==0) E.Detail=Report(I);
            if (I%3==1) { E.PeerWorld=TEXT("w1"); E.ReplicaGuid=TEXT("12345"); E.Role=TEXT("simulated"); }
            R.Add(MoveTemp(E));
        }
    }

    // A debris storm: 10,000 losses and a few rows.
    static void Debris(FRecorder& R,double Start)
    {
        for (int I=0; I<32; ++I)
        {
            auto E=R.Make(TEXT("motion"),TEXT("sample"),TEXT("tick_end"));
            E.Time=Start+I*(2./32);
            R.Add(MoveTemp(E));
        }
        for (int I=0; I<10000; ++I) R.Current->Record(TEXT("contacts"),TEXT("frame_limit"),Start+I*.0002,1);
    }

    // The game thread's time to seal one of those blocks, for 200 fresh recorders. Once straight after the block is
    // filled, and once with the writer's thread asleep, as it is between seals in a game. Asleep times scatter more.
    static void TimeSeals(FAutomationTestBase& Test)
    {
        for (int Asleep=0; Asleep<2; ++Asleep)
        for (int Kind=0; Kind<2; ++Kind)
        {
            TArray<double> Times;
            int32 Rows=0;
            for (int Trial=0; Trial<200; ++Trial)
            {
                auto R=MakeUnique<FRecorder>();
                R->SetMode(EHistory::Full);
                const double Start=1000;
                R->Seal(Start);
                if (Kind==0) Dense(*R,Start); else Debris(*R,Start);
                Rows=R->Current->Rows.Num();
                if (Asleep) FPlatformProcess::Sleep(.005f);
                const double Before=FPlatformTime::Seconds();
                R->Seal(Start+2);
                Times.Add((FPlatformTime::Seconds()-Before)*1e6);
                if (!Test.TestEqual(TEXT("timed block sealed"),R->History.Num(),1)) return;
                R->Writer.Shutdown();
                R->Clear();
            }
            Times.Sort();
            UE_LOG(LogTemp,Display,TEXT("PW_SEAL asleep=%d block=%s rows=%d seals=%d median_us=%.1f p95_us=%.1f max_us=%.1f"),
                Asleep,Kind==0 ? TEXT("dense") : TEXT("debris"),Rows,Times.Num(),
                (Times[99]+Times[100])/2,Times[189],Times.Last());
        }
    }

    static FData Object(std::initializer_list<TPair<const TCHAR*,FString>> Fields)
    {
        auto Out=MakeShared<FJsonObject>();
        for (const auto& Field:Fields) Out->SetStringField(Field.Key,Field.Value);
        return Out;
    }

    // One 2 s block of fixed rows of every kind. The values have many digits, so that rounding shows. The same
    // block number always gives the same rows, so that clips of two layouts can be compared answer by answer.
    static TSharedPtr<FChunk> FixedBlock(int N,double Start,int64& Seq)
    {
        auto B=MakeShared<FChunk>();
        B->Start=Start;
        B->End=Start+2;
        B->Possession=1;
        B->Held.Add(TEXT("IA_Move"),FVector(N%5==3 ? 0 : .5,.5,0));
        B->Keys.Add(TEXT("W"));
        B->Pad.Add(TEXT("Gamepad_LeftX"),.333333343f);
        auto Row=[&](double At,const TCHAR* Track,const TCHAR* Kind,const TCHAR* Source)->FObservation& {
            auto& E=B->Rows.AddDefaulted_GetRef();
            E.Time=E.Last=Start+At;
            E.Sim=12.000000123+N*2+At;
            E.Tick=1000+N*120+int64(At*60);
            E.Seq=++Seq;
            E.Track=Track; E.Kind=Kind; E.Source=Source;
            return E;
        };
        for (int I=0; I<600; ++I)
        {
            const double At=I*(2./600)+1./7000;
            const double T=N*2+At;
            const FVector Pos(100.000123456*N+I*1.23456789,3000/7.+FMath::Sin(T)*40,92.1500001);
            if (I%5<2)
            {
                auto& E=Row(At,TEXT("motion"),TEXT("sample"),TEXT("tick_end"));
                E.Position=Pos;
                if (N==3 && I>=300) E.Position.X+=5000;                  // One jump, for the teleport hint.
                if (N==4 && I>=100) E.Position=FVector(1234.5678912,-9.000000001,92.15);   // Stuck against something.
                E.Velocity=FVector(185.18518518,FMath::Cos(T)*40,0);
                if (N==4 && I>=100) E.Velocity=FVector::ZeroVector;
                E.Eye=E.Position+FVector(0,0,64.0000004);
                E.Look=FVector(-10.123456789,T*7.7777777,0);
                E.Fov=90;
                E.Grounded=I%200!=199;
            }
            else if (I%5==2)
            {
                auto& E=Row(At,TEXT("adapters"),TEXT("snapshot"),TEXT("tick_end"));
                auto Fields=MakeShared<FJsonObject>();
                Fields->SetNumberField(TEXT("pulse"),I%40<10 ? 1 : 0);
                Fields->SetNumberField(TEXT("charge"),(I/100)*(1./3));
                Fields->SetStringField(TEXT("stance"),I<300 ? TEXT("idle") : TEXT("aim"));
                E.Detail=Object({{TEXT("name"),TEXT("test.pulse")},{TEXT("peer"),TEXT("@c1")},{TEXT("world"),TEXT("w1")},
                    {TEXT("generation"),TEXT("g1")},{TEXT("status"),TEXT("ok")},{TEXT("quality"),TEXT("game_thread")}});
                E.Detail->SetNumberField(TEXT("through_tick"),E.Tick);
                E.Detail->SetObjectField(TEXT("fields"),Fields);
                E.Last=E.Time;
            }
            else if (I%5==3 && I%10==3)
            {
                auto& E=Row(At,TEXT("peers"),TEXT("sample"),TEXT("@c1"));
                E.Action=TEXT("pawn_owner");
                E.PeerWorld=TEXT("w1"); E.ReplicaGuid=TEXT("12345"); E.Role=TEXT("simulated");
                E.Position=Pos+FVector(.0004999,0,0);
                E.Look=FVector(.707106781,.707106781,0);
            }
            else if (I%20==4)
            {
                auto& E=Row(At,TEXT("actions"),TEXT("value"),TEXT("enhanced"));
                E.Action=TEXT("IA_Move");
                E.Position=FVector(N%5==3 ? 0 : .7071067811865,N%5==3 ? 0 : .5,0);
                if (N==4) E.Position=FVector(0,1,0);
            }
            else if (I%60==9)
            {
                auto& E=Row(At,TEXT("keys"),(I/60)%2 ? TEXT("up") : TEXT("down"),TEXT("viewport"));
                E.Action=(I/120)%2 ? TEXT("E") : TEXT("LeftMouseButton");
            }
            else if (I%60==19)
            {
                auto& E=Row(At,TEXT("keys"),TEXT("axis"),TEXT("viewport"));
                E.Action=I<300 ? TEXT("MouseX") : TEXT("Gamepad_LeftX");
                E.PadAxis=I>=300;
                E.Position=FVector(I<300 ? -3.14159265358979 : .123456789,0,0);
            }
        }
        {
            auto& E=Row(.11,TEXT("keys"),TEXT("down"),TEXT("viewport")); E.Action=TEXT("MouseScrollUp");
            auto& F=Row(.12,TEXT("keys"),TEXT("down"),TEXT("viewport")); F.Action=TEXT("MouseScrollUp");
        }
        { auto& E=Row(.2,TEXT("input"),TEXT("down"),TEXT("mapped")); E.Action=TEXT("IA_Jump"); }
        {
            auto& E=Row(.25,TEXT("peer_input"),TEXT("value"),TEXT("@c1"));
            E.Action=TEXT("IA_Move"); E.PeerWorld=TEXT("w1"); E.Position=FVector(.25000000001,1./3,0);
        }
        {
            auto& E=Row(.3,TEXT("anim"),TEXT("montage_start"),TEXT("callback"));
            E.Detail=Object({{TEXT("sequences"),N%2 ? TEXT("/Game/A.A") : TEXT("/Game/B.B")},{TEXT("owner"),TEXT("hero")}});
        }
        int64 Contact=0;
        {
            auto& E=Row(.31,TEXT("contacts"),TEXT("block"),TEXT("actor_hit"));
            E.Detail=Object({{TEXT("object"),TEXT("Door")},{TEXT("owner"),TEXT("door")}});
            FSample::Vector(E.Detail,TEXT("normal"),FVector(-.57735026919,.57735026919,.57735026919));
            Contact=E.Seq;
        }
        {
            auto& E=Row(.31,TEXT("objects"),TEXT("incident"),TEXT("snapshot"));
            E.Detail=Object({{TEXT("object"),TEXT("Door")}});
            E.Detail->SetNumberField(TEXT("related"),double(Contact));
            E.Detail->SetNumberField(TEXT("open_angle"),N*(1./7));
        }
        {
            auto& E=Row(.32,TEXT("fx"),TEXT("activated"),TEXT("callback"));
            E.Detail=Object({{TEXT("system"),TEXT("NS_Hit")},{TEXT("owner"),TEXT("door")}});
        }
        for (int I=0; I<3; ++I)
        {
            auto& E=Row(.4+I*.01,TEXT("diagnostics"),TEXT("warning"),TEXT("process_log"));
            E.Detail=Object({{TEXT("category"),TEXT("LogTest")},
                {TEXT("message"),TEXT("\u0414\u0432\u0435\u0440\u044c \u201cGate\u201d is stuck")}});
        }
        if (N%7==0)
        {
            auto& E=Row(.5,TEXT("actors"),TEXT("travel"),TEXT("tick_end"));
            E.Last=E.Time-.4123456789;      // A travel row holds the start of its interval.
            E.Detail=Object({{TEXT("object"),TEXT("Crate")},{TEXT("component"),TEXT("Root")}});
            E.Detail->SetNumberField(TEXT("peak_cm_s"),431.000000123);
        }
        { auto& E=Row(.6,TEXT("aim"),TEXT("edge"),TEXT("look")); E.Detail=Object({{TEXT("object"),TEXT("Door")}}); }
        {
            auto& E=Row(.7,TEXT("environment"),TEXT("change"),TEXT("poll"));
            E.Detail=Object({{TEXT("field"),TEXT("volume")},{TEXT("value"),TEXT("Room")}});
        }
        {
            auto& E=Row(.8,TEXT("state"),TEXT("change"),TEXT("poll"));
            E.Detail=Object({{TEXT("field"),TEXT("movement_config")},{TEXT("value"),TEXT("600.0")},{TEXT("object"),TEXT("hero")}});
        }
        if (N%10==5) { auto& E=Row(1.5,TEXT("markers"),TEXT("bookmark"),TEXT("recorder")); E.Detail.Reset(); }
        if (N%9==2) B->Record(TEXT("contacts"),TEXT("frame_limit"),Start+1.2345678901,3);
        Algo::StableSort(B->Rows,[](const FObservation& A,const FObservation& C){ return A.Time<C.Time; });
        // Rows were numbered as they were made. Number them again in the order of their times.
        int64 Next=Seq-B->Rows.Num();
        TMap<int64,int64> Renumbered;
        for (auto& E:B->Rows) { Renumbered.Add(E.Seq,++Next); E.Seq=Next; }
        for (auto& E:B->Rows)
            if (E.Track==TEXT("objects") && E.Detail)
                E.Detail->SetNumberField(TEXT("related"),double(Renumbered.FindRef(Contact)));
        return B;
    }

    // Saves the fixed rows as one clip and reports the time and the size. -PawnWireFixedClip=<folder> keeps a copy.
    static void FixedClip(FAutomationTestBase& Test)
    {
        int32 Blocks=8;
        FParse::Value(FCommandLine::Get(),TEXT("PawnWireFixedBlocks="),Blocks);
        FClipWriter W;
        auto Clip=MakeShared<FClip>();
        Clip->Metadata.Pool=W.Budget;
        Clip->Id=TEXT("f1f1f1f1f1f1f1f1");
        Clip->Root=FClipWriter::Directory()/Clip->Id;
        Clip->Project=FApp::GetProjectName();
        Clip->Map=TEXT("UEDPIE_0_Fixed");
        Clip->World=TEXT("game");
        Clip->Mode=Clip->Detail=TEXT("Full");
        Clip->PluginVersion=TEXT("fixed");
        Clip->Build=TEXT("fixed");
        Clip->bKeys=true;
        Clip->RequestedSeconds=Blocks*2;
        Clip->HistoryReason=TEXT("Filled");
        Clip->Start=1000;
        Clip->Network=MakeShared<FJsonObject>();
        auto Server=Object({{TEXT("seat"),TEXT("server")},{TEXT("transport"),TEXT("dedicated")},{TEXT("WorldId"),TEXT("w0")}});
        auto Client=Object({{TEXT("seat"),TEXT("@c1")},{TEXT("WorldId"),TEXT("w1")}});
        Client->SetNumberField(TEXT("NetPktLag"),50);
        Clip->Network->SetObjectField(TEXT("@s"),Server);
        Clip->Network->SetObjectField(TEXT("@c1"),Client);
        int64 Seq=0;
        // A save knows its press and marker before its first block is written.
        Clip->Press=Clip->Mark=1000+Blocks*2;
        for (int N=0; N<Blocks; ++N) FixedBlock(N,1000+N*2,Seq);
        Clip->MarkerSeq=Seq+1;
        Seq=0;
        const double Began=FPlatformTime::Seconds();
        double Built=0;
        int64 Rows=0;
        for (int N=0; N<Blocks; ++N)
        {
            const double Before=FPlatformTime::Seconds();
            auto B=FixedBlock(N,1000+N*2,Seq);
            if (N==Blocks-1)
            {
                auto& E=B->Rows.AddDefaulted_GetRef();
                E.Time=E.Last=B->End; E.Sim=12+N*2+2; E.Seq=++Seq;
                E.Track=TEXT("markers"); E.Kind=TEXT("save"); E.Source=TEXT("recorder");
            }
            Rows+=B->Rows.Num();
            B->Charge.Pool=W.Budget;
            if (!Test.TestTrue(TEXT("admit fixed block"),B->Charge.Grow(B->Compact()))) return;
            Built+=FPlatformTime::Seconds()-Before;
            W.Write(Clip,B,B->End);
            B.Reset();
            if (N%4==3) W.Shutdown();
        }
        W.Finish(Clip,1000+Blocks*2,0,0,0);
        W.Shutdown();
        const double Seconds=FPlatformTime::Seconds()-Began-Built;
        FReceipt Result;
        if (!Test.TestTrue(TEXT("fixed receipt"),W.Receive(Result))) return;
        if (!Test.TestEqual(TEXT("fixed clip saved"),Result.Error,FString())) return;
        TArray<FString> Files;
        IFileManager::Get().FindFilesRecursive(Files,*Clip->Root,TEXT("*"),true,false);
        int64 Bytes=0;
        for (const auto& File:Files) Bytes+=IFileManager::Get().FileSize(*File);
        UE_LOG(LogTemp,Display,TEXT("PW_FIXED blocks=%d rows=%lld files=%d bytes=%lld save_s=%.3f"),Blocks,Rows,Files.Num(),Bytes,Seconds);
        FString Keep;
        if (FParse::Value(FCommandLine::Get(),TEXT("PawnWireFixedClip="),Keep))
            Test.TestTrue(TEXT("keep the fixed clip"),FPlatformFileManager::Get().GetPlatformFile().CopyDirectoryTree(
                *(Keep/Clip->Id),*Clip->Root,true));
        W.Remove({Clip->Id});       // Later checks count the clips in this store.
        W.Shutdown();
    }

    // Packs what the writer still holds and gives the credit back, as the game's next frames would.
    static void Drain(FRecorder& R) { R.Writer.Shutdown(); R.Settle(); }
    // The same for saves: runs the writer dry and takes the receipts.
    static void Receive(FRecorder& R) { R.Writer.Shutdown(); R.Update(); }

    // Dense blocks of 2 s on an injected clock, which end at End and cover Seconds and one block more.
    // The first Damaged blocks are sealed with a packing fault. Rows stay 1 ms clear of the seals.
    static TUniquePtr<FRecorder> Filled(int Seconds,double End,int Fault=0,int Damaged=MAX_int32)
    {
        auto R=MakeUnique<FRecorder>();
        R->SetMode(EHistory::Full);
        R->SetSeconds(Seconds);
        const int32 Blocks=(Seconds+1)/2+1;
        R->Begin=End-2*Blocks;
        R->Seal(R->Begin);
        for (int32 I=0; I<Blocks; ++I)
        {
            R->Writer.TrialPackFault=I<Damaged ? Fault : 0;
            Dense(*R,End-2*(Blocks-I)+.001);
            R->Seal(End-2*(Blocks-1-I));
            Drain(*R);
        }
        R->Ended=End;
        return R;
    }

    static FData Manifest(const FString& Id)
    {
        FString Text;
        FData Out;
        if (FFileHelper::LoadFileToString(Text,*(FClipWriter::Directory()/Id/TEXT("manifest.json"))))
            FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text),Out);
        return Out;
    }
    // A number in one of the manifest's objects, or -1.
    static int32 Number(const FString& Id,const TCHAR* Object,const TCHAR* Field)
    {
        const FData M=Manifest(Id);
        const TSharedPtr<FJsonObject>* Inner=nullptr;
        double Value=-1;
        if (M && M->TryGetObjectField(Object,Inner)) (*Inner)->TryGetNumberField(Field,Value);
        return int32(Value);
    }
    static void Remove(FRecorder& R,const TArray<FString>& Ids)
    {
        R.Writer.Remove(Ids);
        R.Writer.Shutdown();
    }

    // Every window keeps its span at a dense rate, with the window's start on either side of a seal.
    static void Windows(FAutomationTestBase& Test)
    {
        for (int Seconds:{1,2,3,30,300,600})
        for (double Offset:{-.001,0.,.001})
        {
            const double End=FPlatformTime::Seconds();
            auto R=Filled(Seconds,End);
            R->Ended=End+Offset;
            R->Seal(R->Ended);
            const FString Case=FString::Printf(TEXT("%d s, %+.0f ms"),Seconds,Offset*1000);
            Test.TestTrue(Case+TEXT(": span kept"),FMath::IsNearlyEqual(R->Kept(),double(Seconds),1e-6));
            Test.TestTrue(Case+TEXT(": old blocks leave"),R->History.Num()<=Seconds/2+2);
            Test.TestTrue(Case+TEXT(": no pressure"),R->Reason().IsEmpty() && R->Pressure.IsEmpty());
            Test.TestEqual(Case+TEXT(": no loss"),R->WindowDrops(),int64(0));
            Test.TestTrue(Case+TEXT(": within the limit"),R->TrialPeak()<=FCaptureBudget::Limit);
            if (Seconds==600 && Offset==0)
            {
                UE_LOG(LogTemp,Display,TEXT("PW_MEMORY history_s=600 blocks=%d used_mib=%.2f peak_mib=%.2f"),
                    R->History.Num(),R->TrialUsed()/1048576.,R->TrialPeak()/1048576.);
                R->Save();
                const FString Id=R->LastId;
                Receive(*R);
                Test.TestEqual(TEXT("600 s receipt"),R->Library.Num(),1);
                for (const TCHAR* Track:{TEXT("adapters"),TEXT("peers"),TEXT("motion")})
                    Test.TestEqual(TEXT("600 s of rows saved"),Number(Id,TEXT("counts"),Track),60000);
                Remove(*R,{Id});
            }
            R->Clear();
            Test.TestEqual(Case+TEXT(": all credit returned"),R->TrialUsed(),int64(FCaptureBudget::Headroom));
        }
    }

    // Two saves of 600 s, then two short ones after history has let go of blocks which the first two hold.
    static void Overlapping(FAutomationTestBase& Test)
    {
        auto R=Filled(600,FPlatformTime::Seconds());
        TArray<FString> Ids;
        auto Save=[&]{ R->Save(); Ids.Add(R->LastId); };
        R->Writer.TrialHold();
        Save();
        Save();
        R->SetSeconds(3);
        Test.TestTrue(TEXT("history lets go of held blocks"),R->History.Num()<=2);
        Save();
        Save();
        Test.TestEqual(TEXT("four saves pending"),R->Pending,4);
        R->Save();
        Test.TestEqual(TEXT("fifth save refused with its reason"),R->Refusal,
            FString(TEXT("Four saves pending. Wait for a receipt before saving again.")));
        R->Writer.TrialRelease();
        Receive(*R);
        Test.TestEqual(TEXT("four receipts"),R->Library.Num(),4);
        for (int I=0; I<Ids.Num(); ++I)
        {
            for (const TCHAR* Track:{TEXT("adapters"),TEXT("peers"),TEXT("motion")})
                Test.TestEqual(TEXT("overlapping save keeps its rows"),Number(Ids[I],TEXT("counts"),Track),I<2 ? 60000 : 300);
            const FData M=Manifest(Ids[I]);
            Test.TestTrue(TEXT("overlapping save reports no loss"),M && M->GetIntegerField(TEXT("drops"))==0);
        }
        Remove(*R,Ids);
        R->Clear();
        Test.TestEqual(TEXT("credit returned after overlapping saves"),R->TrialUsed(),int64(FCaptureBudget::Headroom));
    }

    // How long the writer stays busy when saves of a full window are pressed together beside a recording. A
    // recording counts among the four pending clips, so three saves are the most which can join it.
    static double Backlog(FAutomationTestBase& Test,bool Protect)
    {
        auto R=Filled(600,FPlatformTime::Seconds());
        R->bTail=false;
        R->Manual=R->NewClip(R->Current->Start);
        R->Manual->Mode=TEXT("Manual");
        R->Manual->Detail=TEXT("Full");
        const int32 Blocks=R->History.Num();
        R->ProtectHistory=Protect;
        R->Writer.TrialHold();
        TArray<FString> Ids{R->Manual->Id};
        for (int32 I=0; I<4; ++I)
        {
            const int32 Before=R->Pending;
            R->Save();
            if (R->Pending>Before) Ids.Add(R->LastId);
        }
        // The recording writes a block of its own while the saves wait.
        Dense(*R,R->Current->Start+.001);
        R->Seal(R->Current->Start+2);
        const double From=FPlatformTime::Seconds();
        R->Writer.TrialRelease();
        R->Writer.Shutdown();
        const double Busy=FPlatformTime::Seconds()-From;
        Test.TestTrue(TEXT("backlog history admission"),Protect ? R->Ring && R->Ring->Table.Count>0 : !R->Ring && !R->Writer.HistoryJobs);
        R->ProtectHistory=false;
        R->ResetProtection();
        R->Close(FPlatformTime::Seconds());
        Receive(*R);
        Test.TestEqual(TEXT("backlog receipts"),R->Library.Num(),Ids.Num());
        Test.TestEqual(TEXT("backlog loses no row"),R->Drops,int64(0));
        for (int32 I=1; I<Ids.Num(); ++I)
        {
            const FData M=Manifest(Ids[I]);
            Test.TestTrue(TEXT("backlog save reports no loss"),M && M->GetIntegerField(TEXT("drops"))==0);
        }
        UE_LOG(LogTemp,Display,TEXT("PW_BACKLOG saves=%d blocks=%d seconds=%.3f history=%d jobs=%d"),Ids.Num()-1,Blocks,Busy,int32(Protect),R->Writer.HistoryJobs);
        Remove(*R,Ids);
        R->Clear();
        return Busy;
    }

    // Does the copy on disk make a busy writer slower? The order alternates, so that it cannot pass for the copy.
    static void BacklogPairs(FAutomationTestBase& Test)
    {
        constexpr int32 Pairs=6;
        constexpr double Student=2.571;     // 95%, five degrees of freedom.
        double Logs[Pairs]={}, Mean=0, Square=0;
        for (int32 I=0; I<Pairs; ++I)
        {
            double Seconds[2]={};
            for (int32 Side=0; Side<2; ++Side)
            {
                const bool Protect=(Side==0)==(I%2==1);
                Seconds[int32(Protect)]=Backlog(Test,Protect);
            }
            Logs[I]=FMath::Loge(Seconds[1]/Seconds[0]);
            Mean+=Logs[I]/Pairs;
            UE_LOG(LogTemp,Display,TEXT("PW_BACKLOG pair=%d without=%.3f with=%.3f"),I,Seconds[0],Seconds[1]);
        }
        for (double Value:Logs) Square+=FMath::Square(Value-Mean);
        const double Half=Student*FMath::Sqrt(Square/(Pairs-1)/Pairs);
        UE_LOG(LogTemp,Display,TEXT("PW_BACKLOG pairs=%d ratio=%.4f low=%.4f high=%.4f"),Pairs,
            FMath::Exp(Mean),FMath::Exp(Mean-Half),FMath::Exp(Mean+Half));
        Test.TestTrue(TEXT("the copy adds less than a tenth to a backlog"),FMath::Exp(Mean+Half)<1.10);
    }

    // A writer which does not move: raw blocks pile up, history gives way and says why.
    static void Stalled(FAutomationTestBase& Test)
    {
        double At=FPlatformTime::Seconds();
        auto R=Filled(600,At);
        const int32 Packed=R->History.Num();
        R->Ended=0;
        R->Writer.TrialHold();
        int32 Sealed=0, After=0;
        for (; Sealed<250 && After<3; ++Sealed)
        {
            Dense(*R,At+.001);
            At+=2;
            R->Seal(At);
            if (!R->Pressure.IsEmpty()) ++After;
        }
        R->Ended=At;
        Test.TestEqual(TEXT("stall shortens history for memory"),R->Reason(),FString(TEXT("Memory cap")));
        Test.TestTrue(TEXT("stall keeps some history"),R->History.Num()>0 && R->Kept()<600);
        Test.TestTrue(TEXT("stall stays within the limit"),R->TrialPeak()<=FCaptureBudget::Limit);
        Test.TestEqual(TEXT("stall loses no new row"),R->Drops,int64(0));
        UE_LOG(LogTemp,Display,TEXT("PW_MEMORY stall sealed=%d packed_before=%d history=%d kept_s=%.0f used_mib=%.2f peak_mib=%.2f"),
            Sealed,Packed,R->History.Num(),R->Kept(),R->TrialUsed()/1048576.,R->TrialPeak()/1048576.);
        R->Writer.TrialRelease();
        Drain(*R);
        Test.TestEqual(TEXT("every block packed after the stall"),R->Packing.Num(),0);
        R->Clear();
        Test.TestEqual(TEXT("credit returned after a stall"),R->TrialUsed(),int64(FCaptureBudget::Headroom));
    }

    // What a pending save or the writer holds cannot be freed. At the cap a new block gives way, not the history.
    static void HeldAtCap(FAutomationTestBase& Test)
    {
        // Rows which only a manual recording has, as Record adds them over Lite history.
        auto Mine=[](FRecorder& R,double Start){
            for (int I=0; I<100; ++I)
            {
                auto E=R.Make(TEXT("input"),TEXT("sample"),TEXT("tick_end"));
                E.Time=Start+I*.001;
                E.View=ECaptureView::Manual;
                R.Add(MoveTemp(E));
            }
        };
        for (int32 Variant=0; Variant<3; ++Variant)
        {
            const bool Tail=Variant==1, Recording=Variant==2;
            const FString Case=Tail ? TEXT("save with a tail at the cap") :
                Recording ? TEXT("recording at the cap") : TEXT("save at the cap");
            double At=FPlatformTime::Seconds()-100;
            auto R=Filled(600,At);
            R->Ended=0;
            R->bTail=Tail;
            FString Id;
            if (Recording)
            {
                R->Mode=EHistory::Lite;
                R->Manual=R->NewClip(At);
                R->Manual->Mode=TEXT("Manual");
                R->Manual->Detail=TEXT("Full");
                Id=R->Manual->Id;
            }
            R->Writer.TrialHold();
            if (!Recording)
            {
                // Raw blocks pile up behind the held writer until history gives way, which is the cap.
                for (int32 I=0; I<200 && R->Pressure.IsEmpty(); ++I)
                {
                    Dense(*R,At+.001,.19);
                    At+=.2;
                    R->Seal(At);
                }
                Test.TestFalse(Case+TEXT(": the cap is reached"),R->Pressure.IsEmpty());
                R->Save();
                Id=R->LastId;
                At=FPlatformTime::Seconds();
            }
            const int32 Held=R->History.Num();
            const double Begin=R->Begin;
            // Blocks until one gives way, and one more. Short after a save, so that both lie in its tail.
            const double Step=Recording ? 2 : .2;
            double GapStart=0;
            int32 Gone=0;
            R->Probes.Held.Add(TEXT("W"));
            for (int32 I=0; I<80 && Gone<2; ++I)
            {
                const double Start=R->Current->Start;
                const int64 Before=R->Drops;
                Dense(*R,At+.001,Step*.95);
                if (Recording) Mine(*R,At+.001);
                At+=Step;
                // W goes up in the second block which gives way.
                if (Gone==1) R->Probes.Held.Remove(TEXT("W"));
                R->Seal(At);
                if (R->Drops>Before && !Gone++) GapStart=Start;
            }
            const double GapEnd=At;
            Test.TestEqual(Case+TEXT(": two blocks give way"),Gone,2);
            Test.TestEqual(Case+TEXT(": only their history rows count as lost"),R->Drops,int64(1200));
            Test.TestEqual(Case+TEXT(": the window says the same"),R->WindowDrops(),int64(1200));
            Test.TestFalse(Case+TEXT(": the block after the gap does not hold W"),
                R->Current->Keys.Contains(TEXT("W")));
            if (!Recording)
                Test.TestTrue(Case+TEXT(": history which the save holds stays"),
                    R->History.Num()>=Held-5 && R->Begin<=Begin+5);
            else Test.TestTrue(Case+TEXT(": history stays"),R->History.Num()>0 && R->Begin<GapStart);
            R->Writer.TrialRelease();
            Drain(*R);
            R->Close(At+10);
            Receive(*R);
            Test.TestEqual(Case+TEXT(": the clip is kept"),R->Library.Num(),1);
            const FData M=Manifest(Id);
            if (Test.TestTrue(Case+TEXT(": it has a manifest"),M.IsValid()))
            {
                if (Tail)
                    Test.TestTrue(Case+TEXT(": its tail ends before the gap"),
                        M->GetNumberField(TEXT("tail_actual"))<3 && M->GetNumberField(TEXT("drops"))==0);
                if (Recording)
                    Test.TestEqual(Case+TEXT(": it stopped for memory"),Field(M,TEXT("ended_early")),FString(TEXT("memory")));
            }
            R->Ended=At+10;
            R->Save();
            const FString Later=R->LastId;
            Receive(*R);
            const FData After=Manifest(Later);
            if (Test.TestTrue(Case+TEXT(": a later save"),After.IsValid()))
            {
                Test.TestEqual(Case+TEXT(": it reports the lost rows"),int64(After->GetNumberField(TEXT("drops"))),int64(1200));
                Test.TestTrue(Case+TEXT(": and still has older rows"),Number(Later,TEXT("counts"),TEXT("peers"))>=2000);
                Test.TestEqual(Case+TEXT(": no loss of rows it never had"),Number(Later,TEXT("gaps"),TEXT("input")),-1);
                const TSharedPtr<FJsonObject> *Windows=nullptr, *Window=nullptr;
                if (Test.TestTrue(Case+TEXT(": it names the window"),
                        After->TryGetObjectField(TEXT("loss_windows"),Windows) &&
                        (*Windows)->TryGetObjectField(TEXT("peers"),Window)))
                {
                    const double Span=(*Window)->GetNumberField(TEXT("last"))-(*Window)->GetNumberField(TEXT("first"));
                    Test.TestTrue(Case+TEXT(": which covers the whole gap"),FMath::Abs(Span-(GapEnd-GapStart))<.01);
                    Test.TestEqual(Case+TEXT(": as a recording limit"),Field(*Window,TEXT("reason")),
                        FString(TEXT("recording_limit")));
                }
            }
            Remove(*R,{Id,Later});
            R->Clear();
            Test.TestEqual(Case+TEXT(": all credit returned"),R->TrialUsed(),int64(FCaptureBudget::Headroom));
        }
    }

    static void Faults(FAutomationTestBase& Test)
    {
        // Packing fails: the rows stay as they are, and the save is right.
        {
            auto R=Filled(4,FPlatformTime::Seconds(),1);
            for (const auto& Block:R->History)
                Test.TestTrue(TEXT("failed pack keeps raw rows"),!Block->Packed.IsValid() && Block->Rows.Num()==600);
            R->Save();
            const FString Id=R->LastId;
            Receive(*R);
            Test.TestEqual(TEXT("raw save receipt"),R->Library.Num(),1);
            Test.TestEqual(TEXT("raw save rows"),Number(Id,TEXT("counts"),TEXT("peers")),400);
            Remove(*R,{Id});
        }
        // A damaged pack fails the save which needs it, with its reason, and no other one.
        {
            auto R=Filled(8,FPlatformTime::Seconds(),2,2);
            R->Writer.TrialHold();
            R->Save();
            const FString Damaged=R->LastId;
            R->SetSeconds(3);
            R->Save();
            const FString Healthy=R->LastId;
            R->Writer.TrialRelease();
            Receive(*R);
            Test.TestEqual(TEXT("only the healthy save succeeds"),R->Library.Num(),1);
            Test.TestTrue(TEXT("damaged pack reason"),R->Alerts.ContainsByPredicate([&](const FString& Alert){
                return Alert.Contains(Damaged) && Alert.Contains(TEXT("history_damaged")); }));
            Test.TestFalse(TEXT("damaged save is not published"),Manifest(Damaged).IsValid());
            Test.TestEqual(TEXT("healthy save rows"),Number(Healthy,TEXT("counts"),TEXT("peers")),300);
            Remove(*R,{Healthy});
        }
    }

    // Three seals of a manual recording with three tracks each, so nine records. Then Stop, unless it stopped itself.
    static TUniquePtr<FRecorder> Recorded(TFunctionRef<void(FRecorder&)> Fault,TFunctionRef<void(FRecorder&)> Between,
        TFunctionRef<void(FRecorder&)> Late=[](FRecorder&){})
    {
        auto R=MakeUnique<FRecorder>();
        R->SetMode(EHistory::Full);
        const double Start=FPlatformTime::Seconds()-10;
        R->Seal(Start);
        R->Manual=R->NewClip(Start);
        R->Manual->Mode=TEXT("Manual");
        R->Manual->Detail=TEXT("Full");
        Fault(*R);
        for (int N=0; N<3; ++N)
        {
            for (const TCHAR* Track:{TEXT("motion"),TEXT("input"),TEXT("markers")})
                for (int I=0; I<(Track[0]=='m' && Track[1]=='o' ? 10 : 2); ++I)
                {
                    auto E=R->Make(Track,TEXT("sample"),TEXT("tick_end"));
                    E.Time=Start+N*2+.1+I*.05;
                    R->Add(MoveTemp(E));
                }
            R->Seal(Start+N*2+2);
            if (N==1) Between(*R);
        }
        Late(*R);
        // A late callback can seal a stop marker after the three synthetic blocks.
        const double End=R->History.IsEmpty() ? Start+6 : R->History.Last()->End;
        R->Writer.Shutdown();
        R->Update();                                // Notices a recording which had to stop.
        if (R->Manual) { R->Complete(R->Manual,End); R->Manual.Reset(); }
        Receive(*R);
        return R;
    }

    // What the manifest lists is what the clip holds: its counts, its data file and nothing else.
    static void Consistent(FAutomationTestBase& Test,const FString& Case,const FString& Id,int32 Records)
    {
        const FData M=Manifest(Id);
        if (!Test.TestTrue(Case+TEXT(": published"),M.IsValid())) return;
        int64 Listed=0, Counted=0;
        const auto& Blocks=M->GetArrayField(TEXT("blocks"));
        for (const auto& Block:Blocks) Listed+=int64(Block->AsObject()->GetNumberField(TEXT("n")));
        for (const auto& Count:M->GetObjectField(TEXT("counts"))->Values) Counted+=int64(Count.Value->AsNumber());
        if (Records) Test.TestEqual(Case+TEXT(": records"),Blocks.Num(),Records);
        Test.TestEqual(Case+TEXT(": counts match the records"),Counted,Listed);
        const FString Root=FClipWriter::Directory()/Id;
        Test.TestEqual(Case+TEXT(": data length"),IFileManager::Get().FileSize(*(Root/TEXT("blocks.bin"))),
            int64(M->GetNumberField(TEXT("data_bytes"))));
        TArray<FString> Files;
        IFileManager::Get().FindFiles(Files,*(Root/TEXT("*")),true,true);
        Test.TestEqual(Case+TEXT(": no other file"),Files.Num(),2);
    }

    // The clip ends with the last block which holds a record, and the tracks of that block without one are gaps.
    static void Cut(FAutomationTestBase& Test,const FString& Case,const FString& Id)
    {
        const FData M=Manifest(Id);
        if (!M) return;
        const auto& Blocks=M->GetArrayField(TEXT("blocks"));
        const double End=2*FMath::DivideAndRoundUp(Blocks.Num(),3);
        Test.TestTrue(Case+TEXT(": duration"),FMath::IsNearlyEqual(M->GetNumberField(TEXT("duration")),End,1e-4));
        TSet<FString> Last;
        for (const auto& Block:Blocks)
            if (FMath::IsNearlyEqual(Block->AsObject()->GetNumberField(TEXT("to")),End,1e-4))
                Last.Add(Block->AsObject()->GetStringField(TEXT("track")));
        const TPair<const TCHAR*,int32> Rows[]={{TEXT("motion"),10},{TEXT("input"),2},{TEXT("markers"),2}};
        const auto& Gaps=M->GetObjectField(TEXT("gaps"));
        int32 Missing=0;
        for (const auto& Track:Rows)
        {
            const bool Lost=!Last.Contains(Track.Key);
            Missing+=Lost;
            double Count=0;
            Gaps->TryGetNumberField(Track.Key,Count);
            Test.TestEqual(Case+TEXT(": gap ")+Track.Key,int32(Count),Lost ? Track.Value : 0);
        }
        Test.TestEqual(Case+TEXT(": no other gap"),Gaps->Values.Num(),Missing);
        if (Case==TEXT("full index between blocks"))
            Test.TestFalse(TEXT("omitted block leaves no range"),M->GetObjectField(TEXT("loss_windows"))->HasField(TEXT("motion")));
    }

    static int64 Stored()
    {
        TArray<FString> Files;
        IFileManager::Get().FindFilesRecursive(Files,*FClipWriter::Directory(),TEXT("*"),true,false);
        int64 Bytes=0;
        for (const auto& File:Files) Bytes+=IFileManager::Get().FileSize(*File);
        return Bytes;
    }

    // Each limit and each write fault, with a healthy recording beside it. The stopped clips are copied to
    // PawnWire's Stopped folder with a grant, where the panel script reads them.
    static void SaveFaults(FAutomationTestBase& Test)
    {
        auto Nothing=[](FRecorder&){};
        const FString Copies=FPlatformMisc::GetEnvironmentVariable(TEXT("LOCALAPPDATA"))/TEXT("Stopped/PawnWire/Clips");
        auto Check=[&](const FString& Case,const TCHAR* Reason,int32 Records,
            TFunctionRef<void(FRecorder&)> Fault,TFunctionRef<void(FRecorder&)> Between)
        {
            auto R=Recorded(Fault,Between);
            const FString Id=R->LastId;
            Test.TestEqual(Case+TEXT(": one receipt, no charge"),R->Pending,0);
            Test.TestTrue(Case+TEXT(": no recording left"),!R->Manual);
            if (!Test.TestEqual(Case+TEXT(": kept"),R->Library.Num(),1)) return;
            Consistent(Test,Case,Id,Records);
            Cut(Test,Case,Id);
            FString Ended;
            const FData M=Manifest(Id);
            if (M) M->TryGetStringField(TEXT("ended_early"),Ended);
            Test.TestEqual(Case+TEXT(": says why"),Ended,FString(Reason ? Reason : TEXT("")));
            Test.TestEqual(Case+TEXT(": panel warning"),R->Alerts.ContainsByPredicate([&](const FString& Alert){
                return Alert.Contains(Id) && Alert.Contains(TEXT("Recording stopped early")); }),Reason!=nullptr);
            Test.TestEqual(Case+TEXT(": receipt"),R->Library[0].Summary.Contains(TEXT("stopped early")),Reason!=nullptr);
            if (Reason)
            {
                auto& Disk=FPlatformFileManager::Get().GetPlatformFile();
                Disk.CreateDirectoryTree(*Copies);
                Test.TestTrue(Case+TEXT(": copied"),Disk.CopyDirectoryTree(*(Copies/Id),*(FClipWriter::Directory()/Id),true) &&
                    FFileHelper::SaveStringToFile(TEXT("{\"note\":\"\",\"exclude\":\"\"}"),*(Copies/Id/TEXT("shared.json"))));
                UE_LOG(LogTemp,Display,TEXT("PW_ENDED %s %s"),*Id,Reason);
            }
            Remove(*R,{Id});
            R->Clear();
            Test.TestEqual(Case+TEXT(": all credit returned"),R->TrialUsed(),int64(FCaptureBudget::Headroom));
        };
        Check(TEXT("healthy"),nullptr,9,Nothing,Nothing);
        Check(TEXT("full index"),TEXT("index_limit"),5,[](FRecorder& R){ R.Writer.TrialIndexLimit(5); },Nothing);
        // The limit hits the first record of a block, so the whole block is left out.
        Check(TEXT("full index between blocks"),TEXT("index_limit"),6,[](FRecorder& R){ R.Writer.TrialIndexLimit(6); },
            [](FRecorder& R){ R.Current->Record(TEXT("motion"),TEXT("frame_limit"),R.Current->Start+.5,1); });
        {
            // Room for the manifest of a few records and hardly more.
            const int64 Before=Stored();
            Check(TEXT("full store"),TEXT("store_full"),0,
                [Before](FRecorder& R){ R.Writer.TrialQuota(Before+64*1024+5*321+400); },Nothing);
        }
        // The drive, not the store, runs out of room for more records and the manifest.
        Check(TEXT("full drive"),TEXT("write_failed"),6,Nothing,[](FRecorder& R){ R.Writer.TrialFreeSpace(1000); });
        Check(TEXT("failed flush"),TEXT("write_failed"),3,[](FRecorder& R){ R.Writer.TrialWriteFault(4,3); },Nothing);
        Check(TEXT("no capture budget"),TEXT("memory"),6,Nothing,[](FRecorder& R){ R.Writer.FailCapacity(R.Manual); });
        Check(TEXT("write fails inside a record"),TEXT("write_failed"),4,[](FRecorder& R){ R.Writer.TrialWriteFault(1,4); },Nothing);

        // Only a failed rename has committed work to keep privately.
        for (int Kind:{2,3})
        {
            const FString Case=Kind==2 ? TEXT("no first record") : TEXT("failed rename");
            auto R=Recorded([Kind](FRecorder& R){ R.Writer.TrialWriteFault(Kind); },Nothing);
            const FString Id=R->LastId;
            Test.TestEqual(Case+TEXT(": no clip"),R->Library.Num(),0);
            Test.TestTrue(Case+TEXT(": reason"),R->Alerts.ContainsByPredicate([&](const FString& Alert){
                return Alert.Contains(Id) && Alert.Contains(TEXT("block_write_failed")); }));
            const FString Folder=FClipWriter::Directory()/Id;
            if (Kind==2) Test.TestFalse(Case+TEXT(": no folder"),IFileManager::Get().DirectoryExists(*Folder));
            else
            {
                Test.TestTrue(Case+TEXT(": private checkpoint"),IFileManager::Get().FileSize(*(Folder/TEXT("journal.bin")))>0 &&
                    IFileManager::Get().FileSize(*(Folder/TEXT("blocks.bin.part")))>0 && !Manifest(Id));
            }
            R->Clear();
            Test.TestEqual(Case+TEXT(": all credit returned"),R->TrialUsed(),int64(FCaptureBudget::Headroom));
        }
        // A rolling save while a manual recording is open leaves the room which that recording's manifest needs.
        for (int64 Margin:{1024ll,1024ll*1024})
        {
            const FString Case=FString::Printf(TEXT("save beside a recording, margin %lld"),Margin);
            FString Recording, Rolling;
            auto R=Recorded(Nothing,Nothing,[&](FRecorder& R){
                R.Writer.Shutdown();
                Recording=R.Manual->Id;
                R.Writer.TrialQuota(Stored()+64*1024+10*321+Margin);    // Nine records and one more.
                R.Save();
                Rolling=R.LastId;
            });
            Test.TestTrue(Case+TEXT(": recording kept"),Manifest(Recording).IsValid());
            Test.TestEqual(Case+TEXT(": rolling save"),Manifest(Rolling).IsValid(),Margin>1024);
            Test.TestEqual(Case+TEXT(": refused for room"),R->Alerts.ContainsByPredicate([&](const FString& Alert){
                return Alert.Contains(Rolling) && Alert.Contains(TEXT("quota")); }),Margin==1024);
            Test.TestEqual(Case+TEXT(": store counted"),R->Writer.StorageBytes(),Stored());
            Remove(*R,{Recording,Rolling});
            R->Clear();
        }
        for (int64 Free:{1000ll,64*1024+10*321+32768ll,1024ll*1024*1024})
        {
            const FString Case=FString::Printf(TEXT("drive beside recording %lld"),Free);
            FString Recording,Rolling;
            auto R=Recorded(Nothing,Nothing,[&](FRecorder& R){
                R.Writer.Shutdown();
                Recording=R.Manual->Id;
                R.Writer.TrialFreeSpace(Free);
                R.Save();
                Rolling=R.LastId;
                // Make the open recording attempt another write after the rolling save.
                R.Mark(TEXT("stop"));
                R.Seal(FPlatformTime::Seconds());
            });
            const auto Saved=Manifest(Recording);
            FString Ended;
            if (Saved) Saved->TryGetStringField(TEXT("ended_early"),Ended);
            Test.TestTrue(Case+TEXT(" recording kept"),Saved && Ended==(Free==1000 ? TEXT("write_failed") : TEXT("")));
            if (Saved)
            {
                const auto& Records=Saved->GetArrayField(TEXT("blocks"));
                Test.TestEqual(Case+TEXT(" manual records"),Records.Num(),Free==1000 ? 9 : 10);
                const double Duration=Saved->GetNumberField(TEXT("duration"));
                for (const auto& Record:Records)
                    Test.TestTrue(Case+TEXT(" within duration"),Record->AsObject()->GetNumberField(TEXT("to"))<=Duration);
            }
            const bool Fits=Free>1024*1024;
            Test.TestEqual(Case+TEXT(" rolling saved"),Manifest(Rolling).IsValid(),Fits);
            if (!Fits)
            {
                Test.TestFalse(Case+TEXT(" no folder"),IFileManager::Get().DirectoryExists(*(FClipWriter::Directory()/Rolling)));
                Test.TestTrue(Case+TEXT(" refusal"),R->Alerts.ContainsByPredicate([&](const FString& Alert){
                    // Concurrent admission refuses growth before the manifest write.
                    return Alert.Contains(Rolling) && Alert.Contains(TEXT("disk_full")); }));
            }
            Remove(*R,{Recording,Rolling});
            R->Clear();
        }
        // A save fails after a recording has stopped by itself and before it is finished.
        {
            FString Recording, Failed;
            auto R=Recorded([](FRecorder& R){ R.Writer.TrialIndexLimit(5); },Nothing,[&](FRecorder& R){
                Recording=R.Manual->Id;
                R.Save();
                Failed=R.LastId;
            });
            Test.TestTrue(TEXT("stopped recording kept"),Manifest(Recording).IsValid());
            Test.TestFalse(TEXT("save over the limit failed"),Manifest(Failed).IsValid());
            Test.TestEqual(TEXT("store counted after a failed save"),R->Writer.StorageBytes(),Stored());
            Remove(*R,{Recording});
            R->Clear();
        }
        // A position and a reported number which are not finite are left out, both from a recording and from a
        // block which was packed first. The script reads both clips.
        auto Bad=[](FRecorder& R){
            auto E=R.Make(TEXT("motion"),TEXT("sample"),TEXT("tick_end"));
            E.Time=R.Current->Start+.01;
            E.Position.X=std::numeric_limits<double>::quiet_NaN();
            R.Add(MoveTemp(E));
            auto F=R.Make(TEXT("markers"),TEXT("sample"),TEXT("tick_end"));
            F.Time=R.Current->Start+.02;
            F.Detail=MakeShared<FJsonObject>();
            F.Detail->SetNumberField(TEXT("lost"),std::numeric_limits<double>::infinity());
            F.Detail->SetNumberField(TEXT("kept"),1./3);
            R.Add(MoveTemp(F));
        };
        auto Publish=[&](FRecorder& R,const FString& Id){
            auto& Disk=FPlatformFileManager::Get().GetPlatformFile();
            Disk.CreateDirectoryTree(*Copies);
            Test.TestTrue(TEXT("bad value clip copied"),Disk.CopyDirectoryTree(*(Copies/Id),*(FClipWriter::Directory()/Id),true) &&
                FFileHelper::SaveStringToFile(TEXT("{\"note\":\"\",\"exclude\":\"\"}"),*(Copies/Id/TEXT("shared.json"))));
            UE_LOG(LogTemp,Display,TEXT("PW_ENDED %s bad_value"),*Id);
            Remove(R,{Id});
            R.Clear();
        };
        {
            auto R=Recorded(Bad,Nothing);
            const FString Id=R->LastId;
            Consistent(Test,TEXT("values which are not finite"),Id,9);
            Publish(*R,Id);
        }
        {
            auto R=MakeUnique<FRecorder>();
            R->SetMode(EHistory::Full);
            const double Start=FPlatformTime::Seconds()-10;
            R->Seal(Start);
            Bad(*R);
            R->Seal(Start+2);
            Drain(*R);
            Test.TestTrue(TEXT("a block with bad values is packed"),R->History.Num()==1 && R->History[0]->Packed.IsValid());
            R->Ended=Start+2;
            R->Save();
            const FString Id=R->LastId;
            Receive(*R);
            Test.TestEqual(TEXT("packed bad values receipt"),R->Library.Num(),1);
            Publish(*R,Id);
        }
        // A rolling save which reaches a limit is refused whole.
        {
            auto R=Filled(4,FPlatformTime::Seconds());
            R->Writer.TrialIndexLimit(4);
            R->Save();
            const FString Id=R->LastId;
            Receive(*R);
            Test.TestEqual(TEXT("rolling save over a limit: no clip"),R->Library.Num(),0);
            Test.TestTrue(TEXT("rolling save over a limit: reason"),R->Alerts.ContainsByPredicate([&](const FString& Alert){
                return Alert.Contains(Id) && Alert.Contains(TEXT("index_limit")); }));
            Test.TestFalse(TEXT("rolling save over a limit: no folder"),
                IFileManager::Get().DirectoryExists(*(FClipWriter::Directory()/Id)));
            R->Clear();
        }
    }

    // 480 small changing reports fit one block. Rows which do not fit are still refused for their size.
    static void ReportRows(FAutomationTestBase& Test)
    {
        auto R=MakeUnique<FRecorder>();
        R->SetMode(EHistory::Full);
        R->Seal(FPlatformTime::Seconds());
        for (int I=0; I<480; ++I)
        {
            auto E=R->Make(TEXT("adapters"),TEXT("snapshot"),TEXT("tick_end"));
            E.Detail=Report(I);
            R->Add(MoveTemp(E));
        }
        Test.TestEqual(TEXT("small report rows kept"),R->Current->Rows.Num(),480);
        Test.TestTrue(TEXT("no report row lost"),R->Current->Lost.IsEmpty());
        UE_LOG(LogTemp,Display,TEXT("PW_MEMORY report_rows=480 detail_kib=%d"),R->Current->Bytes/1024);
        auto Large=MakeShared<FJsonObject>();
        Large->SetStringField(TEXT("dump"),FString::ChrN(60000,TEXT('x')));
        for (int I=0; I<20; ++I)
        {
            auto E=R->Make(TEXT("adapters"),TEXT("snapshot"),TEXT("tick_end"));
            E.Detail=Large;
            R->Add(MoveTemp(E));
        }
        Test.TestTrue(TEXT("rows too large are refused"),R->Current->Lost.FindRef(TEXT("adapters"))>0);
        Test.TestEqual(TEXT("refused for their size"),R->Current->LossWindows.FindRef(TEXT("adapters")).Reason,
            FName(TEXT("block_bytes")));
    }

    // Every count is the truth or says that it is at most that, wherever a cut falls.
    static void Losses(FAutomationTestBase& Test)
    {
        const double Start=FMath::FloorToDouble(FPlatformTime::Seconds())-2;
        FTrackLosses Storm, Few, None;
        TArray<double> Times, FewTimes;
        for (int I=0; I<10000; ++I) Times.Add(Start+I*.0002);
        for (int I=0; I<200; ++I) FewTimes.Add(Start+I*.01);
        for (double At:Times) Storm.Record(TEXT("contacts"),TEXT("frame_limit"),At,1);
        for (double At:FewTimes) Few.Record(TEXT("contacts"),TEXT("frame_limit"),At,1);
        auto Count=[](const FTrackLosses& L,double From,double To,bool& AtMost){
            int64 N=0;
            AtMost=false;
            L.VisitLosses(From,To,[&](FName,int32 C,FName,double,double,bool Bound){ N+=C; AtMost|=Bound; });
            return N;
        };
        auto Truth=[](const TArray<double>& All,double From,double To){
            int64 N=0;
            for (double At:All) if (At>=From && At<=To) ++N;
            return N;
        };
        // Both ends of the block, the last exact loss and every slot edge, each also a little before and after.
        TArray<double> Cuts={Start,Times[255],Times[256],Start+2};
        for (int K=0; K<=20; ++K) Cuts.Add(Start+K*.1);
        const int32 Edges=Cuts.Num();
        for (int I=0; I<Edges; ++I)
        {
            const double Edge=Cuts[I];
            Cuts.Add(Edge-1e-4);
            Cuts.Add(Edge+1e-4);
        }
        int32 Wrong=0, Marked=0;
        for (double From:Cuts)
        for (double To:{From+.05,From+.35,Start+2.5})
        {
            bool AtMost=false;
            const int64 N=Count(Storm,From,To,AtMost), True=Truth(Times,From,To);
            if (N<True || (!AtMost && N!=True)) ++Wrong;
            if (AtMost) ++Marked;
            if (Count(Few,From,To,AtMost)!=Truth(FewTimes,From,To) || AtMost) ++Wrong;
            if (Count(None,From,To,AtMost) || AtMost) ++Wrong;
        }
        Test.TestEqual(TEXT("no count below the truth or wrongly exact"),Wrong,0);
        Test.TestTrue(TEXT("divided slots are marked"),Marked>0);
        Test.TestTrue(TEXT("a storm stays small"),Storm.Losses.Num()<=FTrackLosses::ExactLosses+21);

        // The same through real saves, with the cut inside the exact losses, in a slot, on its edge and at the end.
        for (double Offset:{.04,.55,.6,1.999})
        {
            const double End=FPlatformTime::Seconds(), Open=End-2;
            auto R=MakeUnique<FRecorder>();
            R->SetMode(EHistory::Full);
            R->Seal(Open);
            Debris(*R,Open);
            R->Seal(End);
            Drain(*R);
            R->Ended=End;
            R->Begin=Open+Offset;
            R->Save();
            const FString Id=R->LastId;
            Receive(*R);
            if (!Test.TestEqual(TEXT("save with a loss storm"),R->Library.Num(),1)) return;
            int64 True=0;
            for (int I=0; I<10000; ++I) if (Open+I*.0002>=Open+Offset) ++True;
            const int32 Saved=Number(Id,TEXT("gaps"),TEXT("contacts"));
            const FData M=Manifest(Id);
            const TSharedPtr<FJsonObject>* Found=nullptr;
            const TSharedPtr<FJsonObject>* Window=nullptr;
            bool AtMost=false;
            if (M && M->TryGetObjectField(TEXT("loss_windows"),Found) && (*Found)->TryGetObjectField(TEXT("contacts"),Window))
                (*Window)->TryGetBoolField(TEXT("at_most"),AtMost);
            Test.TestTrue(TEXT("saved count is the truth or at most"),Saved>=True && (AtMost || Saved==True));
            Test.TestTrue(TEXT("saved loss range starts in the clip"),Window && (*Window)->GetNumberField(TEXT("first"))>=0);
            UE_LOG(LogTemp,Display,TEXT("PW_MEMORY loss_cut=%.3f truth=%lld saved=%d at_most=%d"),Offset,True,Saved,int32(AtMost));
            Remove(*R,{Id});
        }
    }

    // Only in a run with -LLM: what two overlapping saves of 600 s add to the recorder's memory while they are written.
    // A block filled to both limits: 4096 rows and 2 MiB of detail, the last of each kept for markers.
    static void Full(FRecorder& R,double Start)
    {
        for (int I=0; I<4096; ++I)
        {
            const bool Marker=I>=3968;
            auto E=R.Make(Marker ? TEXT("markers") : I%3==0 ? TEXT("adapters") : I%3==1 ? TEXT("peers") : TEXT("motion"),
                Marker ? TEXT("note") : I%3==0 ? TEXT("snapshot") : TEXT("sample"),TEXT("tick_end"));
            E.Time=Start+I*(2./4200);
            E.Position=FVector(I,2*I,90);
            if (!Marker && I%3==1) { E.PeerWorld=TEXT("w1"); E.ReplicaGuid=TEXT("12345"); E.Role=TEXT("simulated"); }
            if (Marker || I%3==0)
            {
                auto Detail=Report(I);
                const int64 Room=(Marker ? 2048ll*1024 : 1750ll*1024)-R.Current->Bytes;    // Player IDs count too.
                if (FChunk::DetailCost(Detail)<=Room) E.Detail=Detail;
            }
            R.Add(MoveTemp(E));
        }
    }

    static void MemoryPeak(FAutomationTestBase& Test)
    {
#if ENABLE_LOW_LEVEL_MEM_TRACKER
        if (!FLowLevelMemTracker::IsEnabled()) return;
        static const FName Tag(TEXT("PawnWireCapture"));
        auto& Tracker=FLowLevelMemTracker::Get();
        auto Held=[&]{
            Tracker.UpdateStatsPerFrame();
            return Tracker.GetTagAmountForTracker(ELLMTracker::Default,Tag,ELLMTagSet::None);
        };
        PW_RECORDER_MEMORY();
        auto R=Filled(600,FPlatformTime::Seconds());
        const int64 Before=Held();
        int64 Peak=Before;
        TArray<FString> Ids;
        R->Writer.TrialHold();
        for (int I=0; I<2; ++I) { R->Save(); Ids.Add(R->LastId); }
        R->Writer.TrialRelease();
        int32 Samples=0;
        for (; R->Pending && Samples<60000; ++Samples)
        {
            Peak=FMath::Max(Peak,Held());
            FPlatformProcess::Sleep(.001f);
            R->Update();
        }
        Test.TestEqual(TEXT("two receipts under the memory tracker"),R->Library.Num(),2);
        Test.TestTrue(TEXT("the tag counts the recorder"),Before>0 && Samples>10);
        Test.TestTrue(TEXT("two saves add under 20 MiB"),Peak-Before<(20ll<<20));
        UE_LOG(LogTemp,Display,TEXT("PW_MEMORY tag=PawnWireCapture before_mib=%.2f peak_mib=%.2f added_mib=%.2f samples=%d"),
            Before/1048576.,Peak/1048576.,(Peak-Before)/1048576.,Samples);
        Remove(*R,Ids);
        R->Clear();

        // The same with full blocks: the peak while one is packed, then while two saves of eight are written.
        auto F=MakeUnique<FRecorder>();
        F->SetMode(EHistory::Full);
        F->SetSeconds(30);
        const double End=FPlatformTime::Seconds();
        F->Begin=End-16;
        F->Seal(F->Begin);
        auto Sample=[&](int64 From,TFunctionRef<bool()> Busy){
            int64 Top=From;
            for (const double Until=FPlatformTime::Seconds()+60; Busy() && FPlatformTime::Seconds()<Until;)
            {
                Top=FMath::Max(Top,Held());
                FPlatformProcess::Sleep(0);
            }
            return FMath::Max(Top,Held());
        };
        int64 Packing=0;
        for (int32 I=0; I<8; ++I)
        {
            Full(*F,End-2*(8-I)+.001);
            Test.TestEqual(TEXT("full block: rows"),F->Current->Rows.Num(),4096);
            Test.TestTrue(TEXT("full block: detail"),F->Current->Bytes>1700*1024);
            F->Writer.TrialHold();
            F->Seal(End-2*(7-I));
            const int64 Sealed=Held();
            F->Writer.TrialRelease();
            Packing=FMath::Max(Packing,Sample(Sealed,[&]{ F->Settle(); return F->Packing.Num()>0; })-Sealed);
        }
        Test.TestEqual(TEXT("full block: no loss"),F->Drops,int64(0));
        Test.TestTrue(TEXT("full block: packed"),F->History.Num()==8 && F->History[0]->Packed.IsValid());
        F->Ended=End;
        F->Writer.TrialHold();
        Ids.Reset();
        for (int I=0; I<2; ++I) { F->Save(); Ids.Add(F->LastId); }
        const int64 Queued=Held();
        F->Writer.TrialRelease();
        const int64 Saving=Sample(Queued,[&]{ F->Update(); return F->Pending>0; })-Queued;
        Test.TestEqual(TEXT("full block: two receipts"),F->Library.Num(),2);
        Test.TestTrue(TEXT("full block: packing adds under 20 MiB"),Packing<(20ll<<20));
        Test.TestTrue(TEXT("full block: two saves add under 20 MiB"),Saving<(20ll<<20));
        UE_LOG(LogTemp,Display,TEXT("PW_MEMORY full_block rows=4096 packing_added_mib=%.2f saves_added_mib=%.2f budget_peak_mib=%.2f"),
            Packing/1048576.,Saving/1048576.,F->TrialPeak()/1048576.);
        Remove(*F,Ids);
        F->Clear();
#endif
    }

    // A manual recording with two checkpoints, still open.
    static TUniquePtr<FRecorder> Open()
    {
        auto R=MakeUnique<FRecorder>();
        R->SetMode(EHistory::Full);
        const double Start=FPlatformTime::Seconds()-10;
        R->Seal(Start);
        R->Manual=R->NewClip(Start);
        R->Manual->Mode=TEXT("Manual");
        R->Manual->Detail=TEXT("Full");
        for (int32 N=0; N<2; ++N)
        {
            for (int32 I=0; I<10; ++I)
            {
                auto E=R->Make(TEXT("motion"),TEXT("sample"),TEXT("tick_end"));
                E.Time=Start+N*2+.1+I*.05;
                R->Add(MoveTemp(E));
            }
            R->Seal(Start+N*2+2);
        }
        R->Writer.Shutdown();
        return R;
    }

    // What closing the editor does to saves which are still being written. tests/exit_trial.py does it for real.
    static void ExitStops(FAutomationTestBase& Test)
    {
        auto Folder=[](const FString& Id){ return FClipWriter::Directory()/Id; };
        auto Private=[&](const FString& Id){
            return !Manifest(Id) && IFileManager::Get().FileSize(*(Folder(Id)/TEXT("journal.bin")))>0; };
        // No stop grants anything.
        auto Delete=[&](const TArray<FString>& Ids){
            for (const auto& Id:Ids)
            {
                Test.TestFalse(TEXT("closing grants nothing"),FPaths::FileExists(Folder(Id)/TEXT("shared.json")));
                IFileManager::Get().DeleteDirectory(*Folder(Id),false,true);
            }
        };
        // The stop reads every receipt. One for each save leaves none pending, and a second one would go below that.
        auto Saved=[&](FRecorder& R,const FString& Case,const TArray<FString>& Ids){
            Test.TestEqual(Case+TEXT(": none pending"),R.Pending,0);
            for (const auto& Id:Ids)
                Test.TestTrue(Case+TEXT(": published"),Manifest(Id).IsValid() &&
                    R.Library.ContainsByPredicate([&](const FReceipt& Item){return Item.Id==Id;}));
        };
        auto Reported=[](const FRecorder& R,const FString& Id,const TCHAR* Error){
            int32 Count=0;
            for (const auto& Alert:R.Alerts) Count+=Alert.Contains(Id) && Alert.Contains(Error);
            return Count;
        };
        auto Save=[](FRecorder& R,bool Tail,int32 Fault){
            R.Writer.TrialWriteFault(Fault);
            R.bTail=Tail;
            R.Save();
            return R.LastId;
        };
        {
            const FString Case=TEXT("clean close");
            auto R=Open();
            const FString Recording=R->Manual->Id, Rolling=Save(*R,false,0), Tail=Save(*R,true,0);
            R->Shutdown();
            R->Shutdown();    // A second stop adds nothing.
            Saved(*R,Case,{Recording,Rolling,Tail});
            Test.TestTrue(Case+TEXT(": no alert"),R->Alerts.IsEmpty());
            Delete({Recording,Rolling,Tail});
        }
        {
            const FString Case=TEXT("close during a retry");
            auto R=Open();
            const FString Recording=R->Manual->Id, Rolling=Save(*R,false,18);
            R->Writer.TrialWriteFault(18);    // The recording's own publication, which first fails during the close.
            const double Before=FPlatformTime::Seconds();
            R->Shutdown();
            const double Took=FPlatformTime::Seconds()-Before;
            Test.TestTrue(Case+TEXT(": waited for the retries"),Took>1 && Took<4);
            Saved(*R,Case,{Recording,Rolling});
            UE_LOG(LogTemp,Display,TEXT("PW_CLOSE retry seconds=%.3f"),Took);
            Delete({Recording,Rolling});
        }
        {
            const FString Case=TEXT("close with a blocked save which is free again");
            auto R=Open();
            const FString Recording=R->Manual->Id, Rolling=Save(*R,false,9);
            R->Writer.TrialTick(FPlatformTime::Seconds()+4);    // Past its deadline, so it is shown as blocked.
            Test.TestTrue(Case+TEXT(": was offered a retry"),R->Writer.CanRetry());
            R->Shutdown();
            Saved(*R,Case,{Recording,Rolling});
            Delete({Recording,Rolling});
        }
        {
            const FString Case=TEXT("close while two saves stay blocked");
            auto R=Open();
            const FString Recording=R->Manual->Id, Rolling=Save(*R,false,20);
            R->Writer.TrialWriteFault(20);
            // One warning each, naming the clip, although the stop runs twice.
            for (const auto& Warning:{
                    FString::Printf(TEXT("clip %s was not published before the editor closed (publication_blocked). Its private checkpoints were kept."),*Recording),
                    FString::Printf(TEXT("clip %s was not published before the editor closed (publication_blocked). Its private checkpoints were kept."),*Rolling)})
                Test.AddExpectedMessagePlain(Warning,ELogVerbosity::Warning,EAutomationExpectedMessageFlags::Contains,1);
            const double Before=FPlatformTime::Seconds();
            R->Shutdown();
            const double Took=FPlatformTime::Seconds()-Before;
            R->Shutdown();
            Test.TestTrue(Case+TEXT(": one budget for both"),Took>2 && Took<4);
            Test.TestEqual(Case+TEXT(": none pending"),R->Pending,0);
            Test.TestTrue(Case+TEXT(": no receipt for a success"),R->Library.IsEmpty());
            Test.TestEqual(Case+TEXT(": recording reported"),Reported(*R,Recording,TEXT("publication_blocked")),1);
            Test.TestTrue(Case+TEXT(": recording kept"),Private(Recording));
            // Every block of the save was written and checkpointed, so it keeps its files.
            Test.TestEqual(Case+TEXT(": rolling save reported"),Reported(*R,Rolling,TEXT("publication_blocked")),1);
            Test.TestTrue(Case+TEXT(": rolling save kept"),Private(Rolling));
            UE_LOG(LogTemp,Display,TEXT("PW_CLOSE blocked seconds=%.3f"),Took);
            Delete({Recording,Rolling});
        }
        {
            const FString Case=TEXT("late stop");
            auto R=Open();
            const FString Recording=R->Manual->Id, Rolling=Save(*R,false,9), Tail=Save(*R,true,0);
            for (const auto& Id:{Recording,Tail})
                Test.AddExpectedMessagePlain(FString::Printf(TEXT("clip %s was still recording when the editor closed"),*Id),
                    ELogVerbosity::Warning,EAutomationExpectedMessageFlags::Contains,1);
            R->StopCapture(false);
            R->StopCapture(false);
            Saved(*R,Case,{Rolling});
            Test.TestEqual(Case+TEXT(": only the queued save completes"),R->Library.Num(),1);
            Test.TestTrue(Case+TEXT(": recording kept"),!R->Manual && R->Saving.IsEmpty() && Private(Recording));
            Test.TestTrue(Case+TEXT(": unfinished save kept"),Private(Tail));
            Delete({Recording,Rolling,Tail});
        }
    }

    static void HistoryDisk(FAutomationTestBase& Test)
    {
        using namespace Recovery;
        using Storage::Result;
        const auto Base=FPlatformMisc::GetEnvironmentVariable(TEXT("LOCALAPPDATA"));
        if (!Test.TestTrue(TEXT("isolated history store"),FPaths::GetCleanFilename(Base).StartsWith(TEXT("PWPanelCheck-")))) return;
        auto Root=[&](const FString& Case){return Base/TEXT("Reopen")/Case/TEXT("PawnWire/Clips");};
        auto R=MakeUnique<FRecorder>();
        const auto Baseline=R->TrialUsed();
        R->SetMode(EHistory::Lite);
        R->SetSeconds(600);
        R->bKeys=true;
        R->Begin=1000;
        R->Seal(1000);
        int64 Seq=0;
        auto Row=[&](const TCHAR* Track,const TCHAR* Kind,double At)->FObservation&{
            auto& E=R->Current->Rows.AddDefaulted_GetRef();
            E.Time=E.Last=At;
            E.Track=Track;
            E.Kind=Kind;
            E.Source=TEXT("trial");
            E.Tick=E.Seq=++Seq;
            return E;
        };
        auto Start=[&](const FString& Case,double At){
            R->ProtectHistory=true;
            R->Ring=MakeShared<Recent::FRing>();
            auto& C=R->Ring->Identity;
            C=R->SnapshotClip(At);
            C->Root=Root(Case)/C->Id;
        };
        auto Seal=[&](double At){ R->Seal(At); Drain(*R); };
        // At rest the ring holds no room beyond its files, and any other scan counts exactly those.
        auto Exact=[&](const TCHAR* When){
            auto& Live=*R->Ring;
            int64 Files=Storage::JournalSize(*Live.Owner);
            const int64 Journal=Files;
            for (int32 I=0; I<Live.Table.Count; ++I) Files+=Live.Table.Items[I].Length;
            Storage::Guard Lock(Live.Owner->Root);
            Storage::Totals Sum;
            const bool Read=Lock.Locked && Storage::Scan(Live.Owner->Root,Live.Owner->Root+L"\\nobody",Sum)==Result::Ok;
            UE_LOG(LogTemp,Display,TEXT("PW_CHARGE %s files=%lld counted=%lld held=%lld ceiling=%lld"),When,Files,
                Sum.Safety,Sum.Held,Live.Owner->Header.Reservation.Ceiling);
            Test.TestTrue(FString(When)+TEXT(": only its files are counted"),Read && Sum.Safety==Files && !Sum.Held &&
                Live.Owner->Header.Reservation.Ceiling==Journal && Live.Owned.Num()==Live.Table.Count);
        };
        Row(TEXT("markers"),TEXT("bookmark"),1000);
        Seal(1000);
        Test.TestTrue(TEXT("off has no generation or job"),!R->Ring && R->Writer.HistoryJobs==0);
        R->ProtectHistory=true;
        for (int32 Short=1; Short<Recent::MinSeconds; ++Short)
        {
            R->SetSeconds(Short);
            Row(TEXT("markers"),TEXT("bookmark"),1000);
            Seal(1000);
            Test.TestTrue(TEXT("windows below three seconds unsupported"),!R->Ring && R->Writer.HistoryJobs==0 &&
                R->Summary().Contains(TEXT("at least 3 s")));
        }
        R->SetSeconds(600);
        Start(TEXT("disk"),1000);
        for (int32 I=0; I<18; ++I)
        {
            const double T=1000+2*I;
            R->Current->Possession=I<10 ? 1 : 2;
            R->Current->NoBody=false;
            if (I==3)
            {
                R->Current->Keys.Add(TEXT("W"));
                R->Current->Held.Add(TEXT("Move"),FVector::ForwardVector);
                Row(TEXT("keys"),TEXT("reset"),T+.1).Source=TEXT("focus");
                auto& W=Row(TEXT("diagnostics"),TEXT("warning"),T-.1);
                W.Count=2;
                W.Last=T+.1;
                Row(TEXT("diagnostics"),TEXT("error"),T-.2);
                R->Current->ActionsConflict.Observe(TEXT("Duplicate"),T+.2);
            }
            if (I==3 || I==4)
            {
                Row(TEXT("actors"),TEXT("travel"),T+.2).Last=1005;
                Row(TEXT("actors"),TEXT("sample"),T+.3);
            }
            Row(TEXT("peers"),TEXT("sample"),T+.4).PeerWorld=TEXT("w1");
            Row(TEXT("peers"),TEXT("sample"),T+.5).PeerWorld=TEXT("w2");
            Row(TEXT("state"),TEXT("manual_only"),T+.6).View=ECaptureView::Manual;
            for (int32 K=0; K<10; ++K) Row(TEXT("markers"),TEXT("bookmark"),T+.7+K*.1);
            Seal(T+2);
        }
        auto Ring=R->Ring;
        if (!Test.TestTrue(TEXT("15 verified whole seals after wrap"),!Ring->Failed && Ring->Table.Count==15 &&
            Ring->Through==36000000 && Ring->Span==30000000 && Ring->Owned.Num()==15)) return;
        Exact(TEXT("wrapped"));
        Test.TestTrue(TEXT("safety leaves pending and id alone"),!R->Pending && R->LastId.IsEmpty());
        auto Twin=R->SnapshotClip(1006);
        Twin->Root=Root(TEXT("twin"))/Twin->Id;
        Twin->Press=1036;
        Twin->bAfterPlay=true;
        Twin->RequestedSeconds=30;
        if (!Test.TestTrue(TEXT("rolling twin queued"),R->Writer.WriteHistory(Twin,R->History,1036))) return;
        R->Writer.Finish(Twin,1036,0,0,0);
        Drain(*R);
        FReceipt Receipt;
        if (!Test.TestTrue(TEXT("rolling twin saved"),R->Writer.Receive(Receipt) && Receipt.Error.IsEmpty())) return;
        const auto Id=Ring->Identity->Id;
        const auto Generation=Ring->Generation;
        TArray<uint8> Original;
        {
            const auto& Entry=Ring->Table.Items[14];
            const auto Name=Recent::FDisk::Leaf(Generation,Entry.Slot);
            FStage File;
            Journal::FSegment Segment;
            if (!Test.TestTrue(TEXT("read original last segment"),
                File.Acquire(Ring->Identity->Root/Name,Ring->Owned.Find(Name))==Result::Ok &&
                Ring->Read(File,Entry,Segment)==Result::Ok)) return;
            Original=MoveTemp(Segment.Records);
        }
        Ring->Identity->JournalLease->Release();
        R->Ring.Reset();
        std::atomic<bool> Cancel{false};
        auto Attempt=[&](FRequest& Q,EAction Action,const TCHAR* Stop,Result Expected){
            Q.Action=Action;
            Q.Stop=Stop;
            FOutcome O;
            O.Status=Snapshot(Q);
            if (O.Status==Result::Ok) O=Recovery::Apply(Q,Cancel);
            UE_LOG(LogTemp,Display,TEXT("PW_HISTORY %s action=%d stop=%s status=%d state=%d through=%lld"),
                *Q.Root,int32(Action),Stop,int32(O.Status),int32(O.State),O.Through);
            Test.TestTrue(TEXT("history operation status"),O.Status==Expected);
            return O;
        };
        TArray<uint8> Whole;    // What an undamaged copy gives when nothing interrupts it.
        for (const FString Case:{TEXT("quota"),TEXT("discard"),TEXT("newest"),TEXT("middle"),TEXT("torn"),TEXT("spare"),
            TEXT("chosen"),TEXT("chosen_damaged"),TEXT("chosen_missing"),TEXT("chosen_version"),TEXT("staged_damaged"),TEXT("disk")})
        {
            FRequest Q;
            Q.Id=Id;
            Q.History=true;
            Q.Generation=Generation;
            Q.Project=Journal::ProjectIdentity();
            Q.Root=Root(Case);
            const auto Dir=Q.Root/Id;
            if (Case!=TEXT("disk") && !Test.TestTrue(TEXT("copy interrupted history"),
                FPlatformFileManager::Get().GetPlatformFile().CopyDirectoryTree(*Dir,*Ring->Identity->Root,true))) return;
            const auto Slot=[&](int32 I){return Dir/Recent::FDisk::Leaf(Generation,Ring->Table.Items[I].Slot);};
            if (Case==TEXT("torn") || Case==TEXT("newest") || Case==TEXT("middle"))
            {
                const auto Name=Case==TEXT("torn") ? Dir/TEXT("journal.bin") : Slot(Case==TEXT("middle") ? 7 : 14);
                TArray<uint8> Bytes;
                if (!Test.TestTrue(TEXT("read fault input"),FFileHelper::LoadFileToArray(Bytes,*Name) && Bytes.Num()>Ring->Opening.Num()/100)) return;
                Bytes[Case==TEXT("torn") ? Ring->Opening.Num() : Bytes.Num()-1]^=1;
                Test.TestTrue(TEXT("damage fixture"),FFileHelper::SaveArrayToFile(Bytes,*Name));
            }
            if (Case==TEXT("spare"))
                Test.TestTrue(TEXT("extra uncommitted spare"),IFileManager::Get().Copy(*(Dir/Recent::FDisk::Leaf(Generation,32)),*Slot(0))==COPY_OK);
            if (Case.StartsWith(TEXT("chosen")) || Case==TEXT("staged_damaged"))
            {
                // Recover has written its choice and stops: before it made anything from it, or with the data staged.
                const bool Staged=Case==TEXT("staged_damaged");
                const FString File=Dir/TEXT("journal.bin");
                Attempt(Q,EAction::Recover,Staged ? TEXT("blocks.bin") : TEXT("freeze"),Result::Busy);
                TArray<uint8> Before,After;
                if (!Test.TestTrue(TEXT("read the choice"),FFileHelper::LoadFileToArray(Before,*File))) return;
                if (Case==TEXT("chosen"))
                {
                    Attempt(Q,EAction::Recover,TEXT("freeze"),Result::Busy);
                    Test.TestTrue(TEXT("an unchanged choice is not written again"),
                        FFileHelper::LoadFileToArray(After,*File) && Before==After);
                }
                else if (Case==TEXT("chosen_missing"))
                    Test.TestTrue(TEXT("remove a chosen slot"),IFileManager::Get().Delete(*Slot(14)));
                else if (Case==TEXT("chosen_version"))
                {
                    // As if another version wrote the manifest. The control block itself is sound.
                    const int32 At=Ring->Opening.Num();
                    Recent::FControl C;
                    if (!Test.TestTrue(TEXT("whole control block"),Before.Num()>=At+int32(sizeof(C)))) return;
                    FMemory::Memcpy(&C,Before.GetData()+At,sizeof(C));
                    C.ManifestCrc^=1;
                    C.Crc=FCrc::MemCrc32(&C,STRUCT_OFFSET(Recent::FControl,Crc));
                    FMemory::Memcpy(Before.GetData()+At,&C,sizeof(C));
                    Test.TestTrue(TEXT("change the choice"),FFileHelper::SaveArrayToFile(Before,*File));
                }
                else
                {
                    Test.TestTrue(TEXT("read a chosen slot"),FFileHelper::LoadFileToArray(After,*Slot(14)) && After.Num());
                    After.Last()^=1;
                    Test.TestTrue(TEXT("damage a chosen slot"),FFileHelper::SaveArrayToFile(After,*Slot(14)));
                }
                if (Staged)
                {
                    for (const auto Action:{EAction::Inspect,EAction::Recover,EAction::Discard})
                        Attempt(Q,Action,TEXT(""),Result::Conflict);
                    Test.TestTrue(TEXT("everything staged is kept"),IFileManager::Get().FileExists(*Slot(0)) &&
                        IFileManager::Get().FileExists(*File));
                    continue;
                }
                const bool Shorter=Case==TEXT("chosen_damaged") || Case==TEXT("chosen_missing");
                // The rule before 1.6.0's step 6 must fail on the same files.
                Attempt(Q,EAction::Inspect,TEXT("old_rule"),Case==TEXT("chosen") ? Result::Ok : Result::Conflict);
                const auto Again=Attempt(Q,EAction::Inspect,TEXT(""),Result::Ok);
                Test.TestTrue(TEXT("nothing made, so it chooses again"),Again.State==EState::Recoverable &&
                    Again.Through==(Shorter ? 28000000 : 30000000) && (Again.Replayed==Journal::EResult::Damaged)==Shorter);
                Attempt(Q,EAction::Recover,TEXT(""),Result::Ok);
                After.Reset();
                Test.TestTrue(TEXT("recovered after choosing again"),!IFileManager::Get().FileExists(*File) &&
                    FFileHelper::LoadFileToArray(After,*(Dir/TEXT("blocks.bin"))) && Whole.Num() && (After==Whole)==!Shorter);
                continue;
            }
            if (Case==TEXT("quota"))
            {
                const FString Extra=Dir/Recent::FDisk::Leaf(Generation,32);
                int64 Space=Storage::HistoryLimit-IFileManager::Get().FileSize(*(Dir/TEXT("journal.bin")));
                for (const auto& Pair:Ring->Owned) Space-=IFileManager::Get().FileSize(*(Dir/Pair.Key));
                FStage Spare;
                if (!Test.TestTrue(TEXT("fill remaining allowance"),Space>0 && Space<Storage::HistoryLimit &&
                    Spare.Acquire(Extra,nullptr)==Result::Ok && Storage::At(Spare.File,Space) && ::SetEndOfFile(Spare.File))) return;
                Spare.Close();
                const auto Refused=Attempt(Q,EAction::Recover,TEXT(""),Result::Quota);
                Test.TestTrue(TEXT("outputs charged with originals"),Refused.Required>0 && Refused.HistoryFull &&
                    IFileManager::Get().FileExists(*Slot(0)) && !IFileManager::Get().FileExists(*(Dir/TEXT("blocks.bin"))));
                Attempt(Q,EAction::Discard,TEXT(""),Result::Ok);
                continue;
            }
            if (Case==TEXT("discard"))
            {
                for (const auto* Fault:{TEXT("control_io"),TEXT("table_io")})
                {
                    const auto Blocked=Attempt(Q,EAction::Inspect,Fault,Result::IO);
                    Test.TestTrue(TEXT("metadata IO cannot authorize discard"),Blocked.State==EState::Blocked);
                    Attempt(Q,EAction::Discard,Fault,Result::IO);
                }
                Attempt(Q,EAction::Recover,TEXT("size_error"),Result::IO);
                Attempt(Q,EAction::Recover,TEXT("read_error"),Result::IO);
                Attempt(Q,EAction::Recover,TEXT("manifest.json"),Result::Busy);
                Attempt(Q,EAction::Discard,TEXT("slot"),Result::Busy);
                Test.TestTrue(TEXT("discard survives missing frozen slot"),
                    Attempt(Q,EAction::Inspect,TEXT(""),Result::Ok).State==EState::Unproven);
                Attempt(Q,EAction::Discard,TEXT(""),Result::Ok);
                continue;
            }
            if (Case==TEXT("middle"))
            {
                const auto Blocked=Attempt(Q,EAction::Inspect,TEXT("assembly_error"),Result::Ok);
                Test.TestTrue(TEXT("refused assembly offers no older run, only discard"),Blocked.State==EState::Unproven && !Blocked.Required);
                Attempt(Q,EAction::Recover,TEXT("assembly_error"),Result::Conflict);
                Test.TestTrue(TEXT("both runs preserved"),IFileManager::Get().FileExists(*Slot(0)) &&
                    IFileManager::Get().FileExists(*Slot(14)) && !IFileManager::Get().FileExists(*(Dir/TEXT("blocks.bin"))));
            }
            const auto Seen=Attempt(Q,EAction::Inspect,TEXT(""),Result::Ok);
            if (Case==TEXT("torn"))
            {
                Test.TestTrue(TEXT("no fallback after torn control"),Seen.State==EState::Unproven);
                Attempt(Q,EAction::Discard,TEXT(""),Result::Ok);
                continue;
            }
            if (!Test.TestTrue(TEXT("newest contiguous history"),Seen.State==EState::Recoverable &&
                Seen.Through==(Case==TEXT("newest") ? 28000000 : Case==TEXT("middle") ? 14000000 : 30000000))) return;
            if (Case==TEXT("disk"))
            {
                for (const auto* Stop:{TEXT("freeze"),TEXT("blocks.bin"),TEXT("manifest.json"),TEXT("published")})
                    Attempt(Q,EAction::Recover,Stop,Result::Busy);
                Attempt(Q,EAction::Finish,TEXT("slot"),Result::Busy);
                Attempt(Q,EAction::Finish,TEXT(""),Result::Ok);
                TArray<uint8> Output;
                Test.TestTrue(TEXT("unchanged PWB1 bytes"),Original.Num()>0 &&
                    FFileHelper::LoadFileToArray(Output,*(Dir/TEXT("blocks.bin"))) && Output.Num()>=Original.Num() &&
                    !FMemory::Memcmp(Output.GetData()+Output.Num()-Original.Num(),Original.GetData(),Original.Num()));
            }
            else Attempt(Q,EAction::Recover,TEXT(""),Result::Ok);
            if (Case==TEXT("spare"))
                Test.TestTrue(TEXT("read an uninterrupted recovery"),FFileHelper::LoadFileToArray(Whole,*(Dir/TEXT("blocks.bin"))));
        }
        Twin.Reset();
        Ring.Reset();
        Start(TEXT("idle"),1036);
        R->HistorySeconds=30;
        for (int32 I=0; I<33; ++I)
        {
            Row(TEXT("markers"),TEXT("bookmark"),1036+I*.25);
            Seal(1036+(I+1)*.25);
        }
        Test.TestTrue(TEXT("forced seals do not evict eligible slots"),R->Ring->Table.Count==32 && R->Ring->Control.Gap==33);
        Exact(TEXT("full"));
        const FString Busy=R->Ring->Identity->Root/Recent::FDisk::Leaf(R->Ring->Generation,R->Ring->Table.Items[0].Slot);
        Storage::Handle HeldFile(::CreateFileW(*Busy,GENERIC_READ,FILE_SHARE_READ,nullptr,OPEN_EXISTING,0,nullptr));
        R->Writer.TrialHold();
        Row(TEXT("markers"),TEXT("bookmark"),1044.3);
        R->Seal(1045);
        R->Writer.Protect(R->Ring,nullptr,1045,3,false);
        R->Writer.TrialFloor();
        Test.TestTrue(TEXT("cutoff bypasses busy encoder"),R->Ring->Acknowledged==6000000 && R->Ring->Table.Count==8);
        Test.TestTrue(TEXT("busy cleanup still advances floor"),R->Ring->CleanupPending && !R->Ring->Failed);
        if (HeldFile.Value!=INVALID_HANDLE_VALUE) ::CloseHandle(HeldFile.Take());
        R->Writer.TrialRelease();
        Drain(*R);
        Test.TestTrue(TEXT("retirement retries"),!R->Ring->CleanupPending && R->Ring->Owned.Num()==9);
        Exact(TEXT("after a busy file"));
        R->HistorySeconds=3;
        Seal(1047);
        Test.TestTrue(TEXT("idle expiry"),R->Ring->Table.Count==2 && R->Ring->Span==2750000);
        Exact(TEXT("expired"));
        const int64 RejectedBefore=R->Ring->Rejected;
        R->Ring->RejectSpare=true;
        Row(TEXT("markers"),TEXT("bookmark"),1047.5);
        Seal(1048);
        Test.TestTrue(TEXT("failed spare leaves good seal"),R->Ring->Table.Count==1 && R->Ring->Through==11000000);
        Test.TestTrue(TEXT("failed spare counted once"),R->Ring->Rejected==RejectedBefore+1);
        Exact(TEXT("failed spare"));
        R->Writer.Protect(R->Ring,nullptr,1050,2,false);
        R->Writer.TrialFloor();
        Test.TestTrue(TEXT("empty idle ring"),!R->Ring->Table.Count && R->Ring->Owned.IsEmpty());
        Exact(TEXT("empty"));
        R->ResetProtection();
        Drain(*R);
        R->Clear();
        R->Begin=1100;
        R->HistorySeconds=Recent::MinSeconds;
        R->Seal(1100);
        Start(TEXT("overshoot"),1100);
        Row(TEXT("markers"),TEXT("bookmark"),1101);
        Seal(1102.01);
        Test.TestTrue(TEXT("the shortest window holds an ordinary late block"),!R->Ring->Failed &&
            R->Ring->Table.Count==1 && R->Ring->Through==2010000);
        Row(TEXT("markers"),TEXT("bookmark"),1103);
        Seal(1105.02);
        Test.TestTrue(TEXT("a block longer than the window leaves a gap"),!R->Ring->Failed && !R->Ring->Table.Count &&
            !R->Ring->Through && R->Ring->Control.Gap==2 && R->Summary().Contains(TEXT("behind or skipped")));
        R->ResetProtection();
        Drain(*R);
        R->Clear();
        for (int32 Revoke=0; Revoke<2; ++Revoke)
        {
            R->Begin=1200;
            R->HistorySeconds=30;
            R->Seal(1200);
            const FString Case=Revoke ? TEXT("revoke") : TEXT("shorten");
            Start(Case,1200);
            Row(TEXT("markers"),TEXT("bookmark"),1201);
            Seal(1202);
            Row(TEXT("markers"),TEXT("bookmark"),1203);
            Seal(1204);
            auto Active=R->Ring;
            if (!Test.TestTrue(TEXT("two whole seals before selector fault"),Active->Table.Count==2)) return;
            const auto Revision=Active->Control.Revision;
            Active->Fault=TEXT("before_selector");
            R->Writer.Protect(Active,nullptr,1204,30,false);
            R->Writer.TrialFloor();
            Test.TestTrue(TEXT("uncertain rotation stops admission"),Active->Failed && Active->Reload);
            Active->Fault.Reset();
            if (Revoke)
            {
                R->ResetProtection();
                Drain(*R);
                Test.TestTrue(TEXT("revocation after failed rotation"),!Active->Reload && Active->Owned.IsEmpty() &&
                    !IFileManager::Get().FileExists(*(Active->Identity->Root/TEXT("journal.bin"))));
            }
            else
            {
                R->Writer.Protect(Active,nullptr,1204,2,false);
                R->Writer.TrialFloor();
                Test.TestTrue(TEXT("reloads committed revision before shortening"),!Active->Reload &&
                    Active->Control.Revision==Revision+1 && Active->Acknowledged==2000000 && Active->Owned.Num()==1);
                FRequest Short;
                Short.Id=Active->Identity->Id;
                Short.Root=Root(Case);
                Short.Project=Journal::ProjectIdentity();
                Short.Generation=Active->Generation;
                Short.History=true;
                R->Clear();
                Drain(*R);
                Test.TestTrue(TEXT("reopened cutoff excludes expired slot"),
                    Attempt(Short,EAction::Inspect,TEXT(""),Result::Ok).Through==2000000);
                Attempt(Short,EAction::Discard,TEXT(""),Result::Ok);
            }
            R->Clear();
        }
        FHistoryProfile Profile;
        Profile.Values.FindChecked(TEXT("contacts"))=TEXT("off");
        R->ApplyProfile(Profile);
        R->HistorySeconds=30;
        const double Now=FPlatformTime::Seconds();
        R->Begin=Now;
        R->Seal(Now);
        Start(TEXT("customdisk"),Now);
        R->Current->Possession=1;
        R->Current->Keys.Add(TEXT("Y"));
        Test.TestTrue(TEXT("disabled contact never admitted"),R->Add(R->Make(TEXT("contacts"),TEXT("hit"),TEXT("trial")))==INDEX_NONE);
        Row(TEXT("markers"),TEXT("bookmark"),Now);
        Seal(Now);
        auto Old=R->Ring;
        Test.TestTrue(TEXT("custom generation stored"),Old->Table.Count==1 && !Old->Failed);
        R->World=GEditor->GetEditorWorldContext().World();
        R->Writer.TrialHold();
        Row(TEXT("keys"),TEXT("down"),Now).Action=TEXT("X");
        R->SetKeys(false);
        R->World.Reset();
        R->Writer.TrialRelease();
        Drain(*R);
        Test.TestTrue(TEXT("privacy change vetoes queued rows"),!R->Ring && Old->Revoked && !Old->Owned.Num() &&
            !IFileManager::Get().FileExists(*(Old->Identity->Root/TEXT("journal.bin"))));
        Old.Reset();
        Start(TEXT("keysoff"),R->Current->Start);
        Row(TEXT("markers"),TEXT("bookmark"),R->Current->Start+.1);
        Seal(R->Current->Start+2);
        FRequest Q;
        Q.Id=R->Ring->Identity->Id;
        Q.Generation=R->Ring->Generation;
        Q.History=true;
        Q.Root=Root(TEXT("keysoff"));
        Q.Project=Journal::ProjectIdentity();
        R->StopCapture(false);
        Test.TestTrue(TEXT("late stop preserves private generation"),!R->Ring && Discover(Q.Root,Q.Project,Cancel).Num()==1);
        Attempt(Q,EAction::Recover,TEXT(""),Result::Ok);
        R->Clear();
        R->TickClosing(FPlatformTime::Seconds());
        Test.TestTrue(TEXT("revoked generations leave the closing list"),R->Retiring.IsEmpty());
        Test.TestEqual(TEXT("history credits released"),R->TrialUsed(),Baseline);
    }

    // The user's choice, and what becomes of the copy. Each case has a recorder of its own and looks at the disk.
    static void Consent(FAutomationTestBase& Test)
    {
        using namespace Recovery;
        using Storage::Result;
        if (!Test.TestTrue(TEXT("isolated consent store"),OwnClips())) return;
        auto& Files=IFileManager::Get();
        std::atomic<bool> Cancel{false};
        auto World=GEditor->GetEditorWorldContext().World();
        double T=0;
        int64 Seq=0;
        auto Row=[&](FRecorder& R,const TCHAR* Track,const TCHAR* Kind,double At)->FObservation&{
            auto& E=R.Current->Rows.AddDefaulted_GetRef();
            E.Time=E.Last=At;
            E.Track=Track;
            E.Kind=Kind;
            E.Source=TEXT("trial");
            E.Tick=E.Seq=++Seq;
            return E;
        };
        auto Seal=[&](FRecorder& R){
            Row(R,TEXT("markers"),TEXT("bookmark"),T+.5);
            T+=2;
            R.Seal(T);
            Drain(R);
        };
        auto New=[&](bool Protect=true){
            auto R=MakeUnique<FRecorder>();
            R->SetMode(EHistory::Lite);
            T=FPlatformTime::Seconds()-10;
            R->Begin=T;
            R->Seal(T);
            R->Current->Possession=1;
            R->ReportPlay(EPlayEvent::Starting);
            if (Protect)
            {
                Test.TestTrue(TEXT("consent accepted"),R->SetProtection(true));
                T=R->Current->Start;
                Seal(*R);
                Test.TestTrue(TEXT("copy on disk"),R->Ring && R->Ring->Table.Count==1 &&
                    Files.FileExists(*(R->Ring->Identity->Root/TEXT("journal.bin"))));
            }
            return R;
        };
        // Ticks as Update does, with the writer's queue run between.
        auto Tick=[&](FRecorder& R,int32 Count=4,double Step=0){
            for (int32 I=0; I<Count; ++I) { R.TickClosing(FPlatformTime::Seconds()+I*Step); Drain(R); }
        };
        auto Deleted=[&](const FString& Folder){ return !Files.DirectoryExists(*Folder); };
        auto Kept=[&](const TCHAR* What,const TSharedPtr<Recent::FRing>& Ring,bool Discard=true){
            FRequest Q;
            Q.Id=Ring->Identity->Id;
            Q.Root=FClipWriter::Directory();
            Q.Project=Journal::ProjectIdentity();
            Q.Generation=Ring->Generation;
            Q.History=true;
            FOutcome O;
            O.Status=Snapshot(Q);
            if (O.Status==Result::Ok) O=Recovery::Apply(Q,Cancel);
            Test.TestTrue(What,O.Status==Result::Ok && O.State==EState::Recoverable);
            if (!Discard) return;
            Q.Action=EAction::Discard;
            O=FOutcome();
            O.Status=Snapshot(Q);
            if (O.Status==Result::Ok) O=Recovery::Apply(Q,Cancel);
            Test.TestTrue(TEXT("kept copy discarded"),O.State==EState::Discarded);
            Files.DeleteDirectory(*(Q.Root/Q.Id),false,false);
        };
        auto End=[&](FRecorder& R){ R.ReportPlay(EPlayEvent::Ending); R.ReportPlay(EPlayEvent::Ended); };

        // An interrupted copy and a saved clip from before, which nothing below may touch.
        auto First=New();
        auto Old=First->Ring;
        First->StopCapture(false);
        First.Reset();
        const FString OldRoot=Old->Identity->Root;
        auto Hashes=[&]{
            TArray<FString> Names;
            Files.FindFiles(Names,*(OldRoot/TEXT("*")),true,false);
            Names.Sort();
            FString Sum;
            for (const auto& Name:Names) Sum+=Name+LexToString(FMD5Hash::HashFile(*(OldRoot/Name)));
            return Sum;
        };
        const FString Before=Hashes();

        {
            auto R=New(false);
            Seal(*R);
            Test.TestTrue(TEXT("off by default"),!R->Protecting() && !R->Ring && !R->Writer.HistoryJobs);
            R->HistorySeconds=2;
            Test.TestTrue(TEXT("two seconds refused"),!R->SetProtection(true) && !R->Protecting());
            R->HistorySeconds=30;
            // Turned on in the middle of Play. Nothing from before may be written, late rows included.
            Row(*R,TEXT("markers"),TEXT("bookmark"),T+.1).Action=TEXT("EarlierMarker");
            R->World=World;
            Test.TestTrue(TEXT("turned on during Play"),R->SetProtection(true) && !R->Ring);
            R->World.Reset();
            T=R->Current->Start;
            Row(*R,TEXT("diagnostics"),TEXT("warning"),T-.5).Action=TEXT("EarlierWarning");
            auto& Travel=Row(*R,TEXT("actors"),TEXT("travel"),T-1);
            Travel.Last=T+1;
            Travel.Action=TEXT("EarlierTravel");
            Row(*R,TEXT("markers"),TEXT("bookmark"),T+.2).Action=TEXT("LaterMarker");
            Seal(*R);
            FString Text;
            for (int32 I=0; R->Ring && I<R->Ring->Table.Count; ++I)
            {
                const auto& Entry=R->Ring->Table.Items[I];
                const FString Name=Recent::FDisk::Leaf(R->Ring->Generation,Entry.Slot);
                FStage File;
                Journal::FSegment Segment;
                if (File.Acquire(R->Ring->Identity->Root/Name,R->Ring->Owned.Find(Name))!=Result::Ok ||
                    R->Ring->Read(File,Entry,Segment)!=Result::Ok) break;
                for (int32 At=0; At+52<=Segment.Records.Num();)
                {
                    uint32 Stored=0,Raw=0;
                    FMemory::Memcpy(&Stored,Segment.Records.GetData()+At+4,4);
                    FMemory::Memcpy(&Raw,Segment.Records.GetData()+At+8,4);
                    TArray<uint8> Body;
                    Body.SetNumZeroed(Raw+1);
                    if (!FCompression::UncompressMemory(NAME_Zlib,Body.GetData(),Raw,Segment.Records.GetData()+At+52,Stored)) break;
                    Text+=UTF8_TO_TCHAR(Body.GetData());
                    At+=52+Stored;
                }
            }
            Test.TestTrue(TEXT("only rows after the choice are on disk"),Text.Contains(TEXT("LaterMarker")) &&
                !Text.Contains(TEXT("Earlier")));
            // Full and Custom keep the choice with a new copy. Keys too, and the note says so beforehand.
            Test.TestTrue(TEXT("keys note before the click"),R->ProtectionNote().Contains(TEXT("Turning Keys on adds physical keys")));
            auto Lite=R->Ring;
            R->SetKeys(true);
            Test.TestTrue(TEXT("keys start a new copy"),R->Protecting() && !R->Ring && Lite->Revoked &&
                R->ProtectionNote().Contains(TEXT("Includes physical keys")));
            Drain(*R);
            Test.TestTrue(TEXT("copy without keys deleted"),Deleted(Lite->Identity->Root));
            R->SetMode(EHistory::Full);
            Test.TestTrue(TEXT("Full keeps the choice"),R->Protecting());
            FHistoryProfile Profile;
            R->ApplyProfile(Profile);
            Profile.Values.FindChecked(TEXT("contacts"))=TEXT("off");
            R->ApplyProfile(Profile);
            Test.TestTrue(TEXT("Custom keeps the choice"),R->Protecting() && R->HistoryMode()==EHistory::Custom);
            R->SetMode(EHistory::Off);
            Test.TestTrue(TEXT("Off keeps the choice and has no copy"),R->Protecting() && !R->Copies() && !R->CanProtect() &&
                !R->Ring && R->ProtectionNote().StartsWith(TEXT("Needs Lite")));
            const int32 Jobs=R->Writer.HistoryJobs;
            R->Current=MakeShared<FChunk>();    // Off has none of its own. A manual recording does.
            R->Current->Start=T;
            Seal(*R);
            Test.TestTrue(TEXT("nothing is written while Off"),!R->Ring && R->Writer.HistoryJobs==Jobs);
            R->SetMode(EHistory::Lite);
            Test.TestTrue(TEXT("the next mode has it again"),R->Copies() && !R->Ring);
            R->SetProtection(false);
            R->SetMode(EHistory::Off);
            Test.TestTrue(TEXT("Off does not turn it on"),!R->SetProtection(true) && !R->Protecting());
            R->SetMode(EHistory::Lite);
            Test.TestTrue(TEXT("and it stays off"),!R->Protecting());
            Test.TestTrue(TEXT("a new recorder starts without it"),!MakeUnique<FRecorder>()->Protecting());
        }
        {
            // Turned off while a block waits behind a held writer and a recording is open.
            auto R=New();
            auto Ring=R->Ring;
            R->Manual=R->NewClip(R->Current->Start);
            R->Manual->Mode=TEXT("Manual");
            R->Manual->Detail=TEXT("Full");
            const FString Manual=R->Manual->Root;
            R->Writer.TrialHold();
            Row(*R,TEXT("markers"),TEXT("bookmark"),T+.5);
            T+=2;
            R->Seal(T);
            Test.TestTrue(TEXT("turned off"),R->SetProtection(false) && !R->Ring && !R->Protecting());
            R->Writer.TrialRelease();
            Drain(*R);
            Tick(*R);
            Test.TestTrue(TEXT("queued block cannot bring it back"),Ring->Gone && Deleted(Ring->Identity->Root) && R->Retiring.IsEmpty());
            R->Close(T);
            Receive(*R);
            Test.TestTrue(TEXT("the recording survives"),Files.FileExists(*(Manual/TEXT("manifest.json"))));
            R->Writer.Remove({FPaths::GetCleanFilename(Manual)});
            Drain(*R);
        }
        {
            // A normal end. The saved history in RAM still works.
            auto R=New();
            auto Ring=R->Ring;
            End(*R);
            Test.TestTrue(TEXT("nothing is deleted by the event itself"),!R->Ring && !Ring->Revoked && R->Retiring.Num()==1);
            Row(*R,TEXT("markers"),TEXT("bookmark"),T+.5);
            T+=2;
            R->Seal(T);
            Test.TestTrue(TEXT("no copy after the end"),!R->Ring);
            R->Ended=T;
            R->Update();    // Runs although Play has ended.
            Test.TestTrue(TEXT("first look only asks"),Ring->Asked && !Ring->Revoked);
            Drain(*R);
            R->Update();
            Drain(*R);
            R->Update();
            Test.TestTrue(TEXT("normal end deletes the copy"),Ring->Gone && Deleted(Ring->Identity->Root) && R->Retiring.IsEmpty());
            const int32 Saved=R->Pending;
            R->Save();
            Test.TestTrue(TEXT("F9 from RAM still works"),R->Pending>Saved);
            const FString Id=R->LastId;
            Drain(*R);
            Receive(*R);
            Test.TestTrue(TEXT("and is saved"),Files.FileExists(*(FClipWriter::Directory()/Id/TEXT("manifest.json"))));
            R->Clear();
            Test.TestTrue(TEXT("the choice lasts for the next Play"),R->Protecting());
            R->ReportPlay(EPlayEvent::Starting);
            T=FPlatformTime::Seconds();
            R->Begin=T;
            R->Seal(T);
            R->Current->Possession=1;
            Seal(*R);
            Test.TestTrue(TEXT("the next Play has its own copy"),R->Ring && R->Ring!=Ring && R->Ring->Table.Count==1);
            R->SetProtection(false);
            Drain(*R);
            R->Writer.Remove({Id});
            Drain(*R);
        }
        // No proof of a normal end: the last event is missing, its pair belongs to a cancelled start, or an error
        // was reported before the decision or between its two looks.
        for (int32 Case=0; Case<4; ++Case)
        {
            auto R=New();
            auto Ring=R->Ring;
            if (Case==0) R->ReportPlay(EPlayEvent::Ending);
            if (Case==1)
            {
                R->ReportPlay(EPlayEvent::Ending);
                R->ReportPlay(EPlayEvent::Starting);
                R->ReportPlay(EPlayEvent::Ended);
            }
            if (Case>1) End(*R);
            if (Case==3) Tick(*R,1);
            R->ProbeCritical=Case>1;
            Tick(*R,3,2);
            if (Case==3) Test.TestTrue(TEXT("second look refused"),Ring->Asked && !Ring->Revoked);
            if (Case<2) R->Clear();
            Drain(*R);
            Kept(*FString::Printf(TEXT("copy kept without proof, case %d"),Case),Ring);
        }
        {
            // Travel inside one Play. The earlier seconds stay until they are older than the window.
            auto R=New();
            auto Ring=R->Ring;
            R->CloseRing();
            R->Clear();
            Tick(*R);
            Test.TestTrue(TEXT("kept just after travel"),!Ring->Gone && !Ring->Revoked && Ring->Table.Count==1);
            const double Later=FPlatformTime::Seconds()+31;
            for (int32 I=0; I<3; ++I) { R->TickClosing(Later+I); Drain(*R); }
            Test.TestTrue(TEXT("gone after the window"),Ring->Gone && Deleted(Ring->Identity->Root) && R->Retiring.IsEmpty());
        }
        for (int32 Case=0; Case<6; ++Case)
        {
            // The same copy, when a choice it was made under changes. In the last two cases the editor closes at
            // once with Play still open.
            auto R=New();
            auto Ring=R->Ring;
            R->bKeys=true;
            R->CloseRing();
            R->Clear();
            if (Case==0 || Case==4) R->SetMode(EHistory::Off);
            if (Case==1 || Case==5) R->SetKeys(false);
            if (Case==2) R->SetSeconds(2);
            if (Case==3) R->EveryTick(true);
            if (Case>3) R->StopCapture(true);
            else Drain(*R);
            Test.TestTrue(*FString::Printf(TEXT("a changed choice deletes the earlier map's copy, case %d"),Case),
                Ring->Gone && Deleted(Ring->Identity->Root));
        }
        {
            // A shorter window also holds for the earlier map, and a longer one later does not bring it back.
            auto R=New();
            auto Ring=R->Ring;
            R->CloseRing();
            R->Clear();
            R->SetSeconds(5);
            Drain(*R);
            Test.TestTrue(TEXT("shortened on disk"),Ring->Window==5 && Ring->Table.Window==5 && !Ring->Revoked);
            R->SetSeconds(30);
            Drain(*R);
            R->TickClosing(Ring->ClosedAt+4);
            Drain(*R);
            Test.TestTrue(TEXT("kept within the shorter window"),Ring->Window==5 && !Ring->Gone);
            R->TickClosing(Ring->ClosedAt+5.1);
            Drain(*R);
            Test.TestTrue(TEXT("gone after the shorter window"),Ring->Gone && Deleted(Ring->Identity->Root));
        }
        {
            // A map which loads for more than a minute leaves no interrupted recording.
            auto R=New();
            auto Ring=R->Ring;
            R->Ended=FPlatformTime::Seconds()-61;
            R->Update();
            Drain(*R);
            Test.TestTrue(TEXT("expires during a long load"),!R->Ring && Ring->Gone && Deleted(Ring->Identity->Root));
        }
        {
            // The statistics promise a copy only while there is one.
            const TCHAR* Promise=TEXT("also kept on disk");
            auto R=New(false);
            Test.TestTrue(TEXT("statistics without the choice"),R->Statistics(true).Contains(TEXT("No crash recovery")));
            R->SetProtection(true);
            Test.TestTrue(TEXT("statistics before the first block"),!R->Statistics(true).Contains(Promise) &&
                R->Statistics(true).Contains(TEXT("No current disk copy yet")));
            T=R->Current->Start;
            Seal(*R);
            Test.TestTrue(TEXT("statistics with a copy"),R->Statistics(true).Contains(Promise));
            FString Short;
            R->Statistics(false,&Short);
            Test.TestTrue(TEXT("toolbar statistics with a copy"),Short.Contains(TEXT("  Disk ")) && Short.EndsWith(TEXT("s ago")));
            R->Ring->Failed=true;
            Test.TestTrue(TEXT("statistics while paused"),!R->Statistics(true).Contains(Promise) &&
                R->Statistics(true).Contains(TEXT("is paused")));
            R->Ring->Failed=false;
            R->SetSeconds(2);
            Drain(*R);
            Test.TestTrue(TEXT("statistics below three seconds"),R->Protecting() && !R->Statistics(true).Contains(Promise));
        }
        for (int32 Close=0; Close<3; ++Close)
        {
            // A file which cannot be deleted, then a retry, or the editor closes while it still fails. In the last
            // case the disk does not take the mark either, and the status must not claim that it did.
            auto R=New();
            auto Ring=R->Ring;
            const FString Busy=Ring->Identity->Root/Recent::FDisk::Leaf(Ring->Generation,Ring->Table.Items[0].Slot);
            Storage::Handle Held(::CreateFileW(*Busy,GENERIC_READ,FILE_SHARE_READ,nullptr,OPEN_EXISTING,0,nullptr));
            if (Close==2) Ring->Fault=TEXT("control_write");
            End(*R);
            Tick(*R,4,2);
            Test.TestTrue(TEXT("a failed deletion is shown"),!Ring->Gone && Ring->Marked==(Close!=2) && R->Retiring.Num()==1 &&
                R->ProtectionStatus().Contains(TEXT("could not be deleted")) &&
                R->ProtectionStatus().Contains(Close==2 ? TEXT("could still be recovered") : TEXT("no longer be recovered")));
            if (Close==1)
            {
                Test.AddExpectedMessagePlain(FString::Printf(TEXT("recent history %s could not be deleted"),*Ring->Identity->Id),
                    ELogVerbosity::Warning,EAutomationExpectedMessageFlags::Contains,1);
                R->FinishClosing();
                R.Reset();
                Ring->Identity->JournalLease->Release();     // The recorder's own reference would have gone with it.
                FItem Item;
                Item.Id=Ring->Identity->Id;
                Item.History=Item.Request.History=Item.Checked=true;
                Item.Request.Id=Item.Id;
                Item.Request.Root=FClipWriter::Directory();
                Item.Request.Project=Journal::ProjectIdentity();
                Item.Request.Generation=Ring->Generation;
                ::CloseHandle(Held.Take());
                Item.Outcome.Status=Snapshot(Item.Request);
                if (Item.Outcome.Status==Result::Ok) Item.Outcome=Recovery::Apply(Item.Request,Cancel);
                Test.TestTrue(TEXT("what remains can only be discarded"),Item.Outcome.State==EState::Unproven &&
                    Item.Outcome.Revoked && Item.Describe().Contains(TEXT("turned off or no longer needed")));
                Item.Request.Action=EAction::Discard;
                if (Snapshot(Item.Request)==Result::Ok) Item.Outcome=Recovery::Apply(Item.Request,Cancel);
                Test.TestTrue(TEXT("and is"),Item.Outcome.State==EState::Discarded);
                Files.DeleteDirectory(*(Item.Request.Root/Item.Id),false,false);
                continue;
            }
            ::CloseHandle(Held.Take());
            R->TickClosing(FPlatformTime::Seconds()+20);
            Drain(*R);
            R->TickClosing(FPlatformTime::Seconds()+20);
            Test.TestTrue(TEXT("the retry deletes it"),Ring->Gone && Deleted(Ring->Identity->Root) && R->Retiring.IsEmpty());
        }
        for (int32 Case=0; Case<4; ++Case)
        {
            // Closing the editor: after a normal end, with an error, with Play still open, and without objects.
            auto R=New();
            auto Ring=R->Ring;
            if (Case!=2) End(*R);
            R->ProbeCritical=Case==1;
            R->StopCapture(Case!=3);
            if (!Case) Test.TestTrue(TEXT("clean close leaves nothing"),Ring->Gone && Deleted(Ring->Identity->Root));
            else Kept(*FString::Printf(TEXT("close keeps the copy, case %d"),Case),Ring);
        }
        Test.TestTrue(TEXT("earlier interrupted copy unchanged"),!Before.IsEmpty() && Hashes()==Before);
        Kept(TEXT("earlier interrupted copy still recoverable"),Old);
        UE_LOG(LogTemp,Display,TEXT("PW_CONSENT errors=%d"),int32(Test.HasAnyErrors()));
    }

    static void CheckHistory(FAutomationTestBase& Test)
    {
        if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireBacklog"))) { BacklogPairs(Test); return; }
        Losses(Test);
        ReportRows(Test);
        Faults(Test);
        SaveFaults(Test);
        Windows(Test);
        Overlapping(Test);
        if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireJournalTrial")))
        {
            HistoryDisk(Test);
            Consent(Test);
        }
        Stalled(Test);
        HeldAtCap(Test);
        MemoryPeak(Test);
        ExitStops(Test);
    }
};

// Exercise the real queue and serialized index in an isolated clip store.
static void CheckRollingWriter(FAutomationTestBase& Test)
{
    for (int Trial=0; Trial<4; ++Trial)
    {
        FClipWriter W;
        auto Clip=MakeShared<FClip>();
        Clip->Metadata.Pool=W.Budget;
        Clip->Id=FGuid::NewGuid().ToString(EGuidFormats::Digits).Left(16).ToLower();
        Clip->Root=FClipWriter::Directory()/Clip->Id;
        Clip->Project=FApp::GetProjectName();
        Clip->Start=11;
        Clip->Press=Clip->Mark=12;
        Clip->Mode=Trial==3 ? TEXT("Manual") : TEXT("Lite");
        Clip->Detail=Trial==3 ? TEXT("Full") : TEXT("Lite");
        auto Block=MakeShared<FChunk>();
        Block->Start=10;
        Block->End=12.004;
        Block->ActionsConflict.Observe(TEXT("IA_Old"),10.5);
        Block->ActionsConflict.Observe(TEXT("IA_Shared"),11.1);
        Block->PeerConflict.Observe(TEXT("IA_Old"),10.45);
        Block->Rows.Reserve(512);
        const auto Allocation=Block->Rows.GetAllocatedSize();
        auto Put=[&](double Time,FName Track,FName Kind){
            FObservation E;
            E.Time=Time; E.Track=Track; E.Kind=Kind; E.Source=TEXT("test");
            E.Seq=Block->Rows.Num()+1;
            Block->Rows.Add(E);
        };
        Put(10.999,TEXT("input"),TEXT("expired"));
        Put(11,TEXT("input"),TEXT("down"));
        Put(11.999,TEXT("input"),TEXT("up"));
        Put(12,Trial!=0 ? TEXT("markers") : TEXT("input"),TEXT("save"));
        Put(12.002,TEXT("input"),TEXT("late"));
        Clip->MarkerSeq=Trial ? 4 : 0;
        Clip->bAfterPlay=!Trial;
        Put(11.5,TEXT("visuals"),TEXT("change"));
        Block->Rows.Last().View=ECaptureView::Manual;
        Put(11.6,TEXT("state"),TEXT("refresh"));
        Block->Rows.Last().View=ECaptureView::Rolling;
        Block->ManualLoss=MakeUnique<FTrackLosses>();
        Block->ManualLoss->Record(TEXT("visuals"),TEXT("frame_limit"),11.5,2);
        Block->Record(TEXT("state"),TEXT("frame_limit"),11.6,1);
        Put(10.999,TEXT("diagnostics"),TEXT("warning"));
        Block->Rows.Last().Count=2;
        Block->Rows.Last().Last=11.001;
        Put(11.999,TEXT("diagnostics"),TEXT("warning"));
        Block->Rows.Last().Count=2;
        Block->Rows.Last().Last=12.001;
        Put(10.75,TEXT("keys"),TEXT("down"));
        Block->Rows.Last().Action=TEXT("Z");
        Block->Pad.Add(TEXT("Gamepad_LeftX"),.5f);
        Block->Held.Add(TEXT("Move"),FVector::ForwardVector);
        for (FName Track:{FName(TEXT("keys")),FName(TEXT("actions"))})
        {
            Block->ManualLoss->Record(Track,TEXT("block_rows"),10.99,1);
            Block->Lost.Add(Track,1);
            Block->LossWindows.FindOrAdd(Track).Include(TEXT("block_rows"),10.99,10.99);
        }
        Block->Rows.Shrink();
        if (Trial==2)
        {
            Block->IndexCredit=MakeShared<FCaptureCharge>();
            Block->IndexCredit->Pool=W.Budget;
            Test.TestTrue(TEXT("prepaid index"),Block->IndexCredit->Grow(Block->IndexCost()));
        }
        Block->Lost.Add(TEXT("contacts"),1);
        Block->LossWindows.FindOrAdd(TEXT("contacts")).Include(TEXT("test"),10.999,10.999);
        FCaptureCharge Load;
        Load.Pool=W.Budget;
        Test.TestTrue(TEXT("fill pool"),Load.Grow(FCaptureBudget::Limit-W.Budget->Used.load()-(Trial==2 ? 0 : (Trial==3 ? 3 : Trial==0 ? 2 : 1)*FBlockIndex::Charge)));
        Test.TestTrue(TEXT("queue"),W.WriteHistory(Clip,{Block},12));
        W.Finish(Clip,12,0,0,0);
        W.Shutdown();
        FReceipt Result;
        Test.TestTrue(TEXT("receipt"),W.Receive(Result));
        UE_LOG(LogTemp,Display,TEXT("PW_WINDOW trial=%d row=%d reserved=%lld compact=%lld index=%d gap=%d error=%s"),
            Trial,int32(sizeof(FObservation)),int64(Allocation),int64(Block->Rows.GetAllocatedSize()),
            Clip->Index.Num(),Clip->Gaps.FindRef(TEXT("contacts")),*Result.Error);
        if (Result.Error.IsEmpty())
        {
            const auto Saved=FRecorderTrial::Manifest(Clip->Id);
            TArray<FString> Conflicts;
            const FData* Tracks=nullptr;
            const FData* Local=nullptr;
            Test.TestTrue(TEXT("only named conflicts in window"),Saved &&
                Saved->TryGetObjectField(TEXT("action_name_conflicts"),Tracks) && (*Tracks)->Values.Num()==1 &&
                (*Tracks)->TryGetObjectField(TEXT("actions"),Local) &&
                (*Local)->TryGetStringArrayField(TEXT("names"),Conflicts) && !(*Local)->GetBoolField(TEXT("more")) &&
                Conflicts.Num()==1 && Conflicts[0]==TEXT("IA_Shared"));
        }
        Test.TestFalse(TEXT("no stale held baselines"),Clip->Index.ContainsByPredicate([](const auto& Entry){
            return Entry.Track==TEXT("keys") || Entry.Track==TEXT("actions");
        }));
        Test.TestEqual(TEXT("manual extras"),Clip->Totals.Contains(TEXT("visuals")),Trial==3);
        Test.TestEqual(TEXT("manual loss"),Clip->Gaps.FindRef(TEXT("visuals")),Trial==3 ? 2 : 0);
        Test.TestEqual(TEXT("rolling loss"),Clip->Gaps.FindRef(TEXT("state")),Trial==3 ? 0 : 1);
        if (Trial!=1) Test.TestEqual(TEXT("rolling extras"),Clip->Totals.Contains(TEXT("state")),Trial!=3);
        Test.TestEqual(TEXT("exact row window"),Clip->Totals.FindRef(TEXT("input")),Trial!=0 ? 2 : 3);
        Test.TestEqual(TEXT("crossing groups"),Clip->Gaps.FindRef(TEXT("diagnostics")),2);
        Test.TestEqual(TEXT("no guessed counts"),Clip->Totals.FindRef(TEXT("diagnostics")),0);
        Test.TestEqual(TEXT("expired loss"),Clip->Gaps.FindRef(TEXT("contacts")),0);
        if (Trial==1) Test.TestTrue(TEXT("capacity refusal"),Result.Error.Contains(TEXT("metadata_budget")));
        else Test.TestTrue(TEXT("index fits"),Result.Error.IsEmpty());
        if (Result.Error.IsEmpty())
        {
            W.Remove({Clip->Id});
            W.Shutdown();
        }
    }
}

// Keep index capacity and optional name hints honest on a long series of actual files.
static void CheckSparseIndex(FAutomationTestBase& Test)
{
    FClipWriter W;
    auto Clip=MakeShared<FClip>();
    Clip->Metadata.Pool=W.Budget;
    Clip->Id=FGuid::NewGuid().ToString(EGuidFormats::Digits).Left(16).ToLower();
    Clip->Root=FClipWriter::Directory()/Clip->Id;
    Clip->Project=FApp::GetProjectName();
    Clip->Start=10;
    Clip->Press=Clip->Mark=610;
    Clip->bAfterPlay=true;
    Clip->Mode=Clip->Detail=TEXT("Lite");
    TArray<TSharedPtr<FChunk>> Seals;
    for (int N=0;N<300;++N)
    {
        auto B=MakeShared<FChunk>();
        B->Start=10+N*2;
        if (N==0 || N==9) B->Record(TEXT("motion"),TEXT("frame_limit"),B->Start+1,1);
        B->End=B->Start+2;
        FObservation E;
        E.Time=B->Start+1;
        E.Track=TEXT("objects");
        E.Kind=TEXT("fixture");
        E.Source=TEXT("test");
        E.Seq=N+1;
        E.Detail=MakeShared<FJsonObject>();
        E.Detail->SetStringField(TEXT("object"),N==0 ? FString::ChrN(128,TCHAR(0x9580)) :
            FString::ChrN(126,TEXT('a'))+TCHAR(0x9580));
        if (N==1)
        {
            E.Detail->SetStringField(TEXT("object"),TEXT("Door"));
            E.Detail->SetStringField(TEXT("owner"),TEXT("door"));
        }
        B->Rows.Add(MoveTemp(E));
        B->Charge.Pool=W.Budget;
        Test.TestTrue(TEXT("admit sparse block"),B->Charge.Grow(B->Compact()));
        B->IndexCredit=MakeShared<FCaptureCharge>();
        B->IndexCredit->Pool=W.Budget;
        Test.TestTrue(TEXT("rolling index credit"),B->IndexCredit->Grow(B->IndexCost()));
        Seals.Add(MoveTemp(B));
    }
    Test.TestTrue(TEXT("queue sparse index"),W.WriteHistory(Clip,Seals,610));
    W.Finish(Clip,610,0,0,0);
    W.Shutdown();
    FReceipt Result;
    if (!Test.TestTrue(TEXT("sparse receipt"),W.Receive(Result) && Result.Error.IsEmpty())) return;
    int64 Allocated=Clip->Index.GetAllocatedSize()+Clip->Credits.GetAllocatedSize();
    const int64 Reserved=Seals.Num()*FBlockIndex::Charge;
    for (const auto& Entry:Clip->Index) Allocated+=Entry.Json.GetAllocatedSize();
    Test.TestEqual(TEXT("one index per seal"),Clip->Index.Num(),300);
    Test.TestTrue(TEXT("index allocation within charge"),Allocated<=Reserved && !Clip->Metadata.Bytes);
    const FString Path=Clip->Root/TEXT("manifest.json");
    FString Manifest;
    FData Parsed;
    if (FFileHelper::LoadFileToString(Manifest,*Path) && ReadJson(Manifest,Parsed))
    {
        const auto& Blocks=Parsed->GetArrayField(TEXT("blocks"));
        const FData* Windows=nullptr;
        const FData* Motion=nullptr;
        const FValues* Ranges=nullptr;
        Test.TestTrue(TEXT("two separated motion gaps"),Parsed->TryGetObjectField(TEXT("loss_windows"),Windows) &&
            (*Windows)->TryGetObjectField(TEXT("motion"),Motion) && (*Motion)->TryGetArrayField(TEXT("ranges"),Ranges) &&
            Ranges->Num()==2);
        if (Test.TestEqual(TEXT("all blocks reopened"),Blocks.Num(),300))
        {
            Test.TestFalse(TEXT("oversized hint entirely omitted"),Blocks[0]->AsObject()->HasField(TEXT("objects")));
            Test.TestEqual(TEXT("case-sensitive hints"),Blocks[1]->AsObject()->GetArrayField(TEXT("objects")).Num(),2);
            const auto& Last=Blocks.Last()->AsObject()->GetArrayField(TEXT("objects"));
            Test.TestTrue(TEXT("unicode hint retained"),Last.Num()==1 && Last[0]->AsString()==FString::ChrN(126,TEXT('a'))+TCHAR(0x9580));
        }
    }
    else Test.AddError(TEXT("cannot reopen index"));
    UE_LOG(LogTemp,Display,TEXT("PW_COMPACT entries=300 index_allocated=%lld index_charge=%lld manifest=%lld blocks=%lld"),
        Allocated,Reserved,IFileManager::Get().FileSize(*Path),Clip->Size);
    W.Remove({Clip->Id});
    W.Shutdown();
}

