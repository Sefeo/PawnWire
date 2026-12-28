// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"
#include "Async/Async.h"
#include "Engine/GameViewportClient.h"
#include "Framework/Application/SlateApplication.h"
#include "Widgets/SViewport.h"
#include "ImageUtils.h"
#include "UnrealClient.h"
#include "Misc/FileHelper.h"
#include "Misc/ScopeExit.h"
#include "Slate/SGameLayerManager.h"

namespace PawnWire
{
// Only ever read the selected game viewport. Never capture the desktop or editor window.
struct FLiveCapture
{
    // Set by the launch flag, and changed by the editor menu.
    static inline bool bAllowed=false;
    static bool Permitted() { return bAllowed; }

    static bool Available(UGameViewportClient* V)
    {
        return Permitted() && FApp::CanEverRender() && FSlateApplication::IsInitialized() && V && V->GetGameViewportWidget() && V->Viewport && V->Viewport->GetSizeXY().GetMin()>0;
    }

    // Slate paints nothing into a minimized window, so a capture of it fails. Offscreen rendering paints anyway.
    static bool Minimized(UGameViewportClient* V)
    {
        if (!FSlateApplication::IsInitialized() || FSlateApplication::Get().IsRenderingOffScreen() || !V) return false;
        const auto Widget=V->GetGameViewportWidget();
        if (!Widget) return false;
        const auto Window=FSlateApplication::Get().FindWidgetWindow(Widget.ToSharedRef());
        return Window && Window->IsWindowMinimized();
    }

    static bool Valid(const FObject& Q)
    {
        double Width=0;
        return (!Q->HasField(TEXT("width")) || (Q->TryGetNumberField(TEXT("width"),Width)
            && Width>=64 && Width<=4096 && Width==int32(Width)))
            && (!Q->HasField(TEXT("hud")) || Q->HasTypedField<EJson::Boolean>(TEXT("hud")));
    }

    static FObject Capture(UGameViewportClient* V,const FObject& Q, TFuture<FObject>* Deferred=nullptr)
    {
        if (!Permitted()) return Status(TEXT("capture_disabled"));
        if (!Valid(Q)) return Status(TEXT("invalid_capture"));
        if (Minimized(V)) return Status(TEXT("window_minimized"));
        if (!Available(V))
        {
            auto R=Status(TEXT("unsupported"));
            R->SetStringField(TEXT("reason"),TEXT("rendered_viewport_required"));
            return R;
        }
        bool Hud=true;
        Q->TryGetBoolField(TEXT("hud"),Hud);
        TArray<FColor> Pixels;
        auto Size=V->Viewport->GetSizeXY();
        if (int64(Size.X)*Size.Y>33554432) return Status(TEXT("capture_too_large"));
        {
            // Backbuffers may already be discarded by the time a command reaches
            // the game thread. Redraw only the viewport widget for both modes.
            auto Layer=V->GetGameLayerManager();
            if (!Hud && !Layer) return Status(TEXT("game_layer_unavailable"));
            const float Opacity=Hud ? 1.f : Layer->AsWidget()->GetRenderOpacity();
            if (!Hud) Layer->AsWidget()->SetRenderOpacity(0.f);
            ON_SCOPE_EXIT { if (!Hud) Layer->AsWidget()->SetRenderOpacity(Opacity); };
            auto Widget=V->GetGameViewportWidget();
            FIntVector Dims=FIntVector::ZeroValue;
            if (!Widget || !FSlateApplication::IsInitialized() ||
                !FSlateApplication::Get().TakeScreenshot(Widget.ToSharedRef(),Pixels,Dims))
                return Status(TEXT("slate_capture_failed"));
            Size=FIntPoint(Dims.X,Dims.Y);
        }
        if (Size.GetMin()<=0 || Pixels.Num()!=int64(Size.X)*Size.Y) return Status(TEXT("invalid_frame"));
        int32 Width=Size.X;
        Q->TryGetNumberField(TEXT("width"),Width);
        auto Encode = [Pixels=MoveTemp(Pixels), Size, Width, Hud]() mutable -> FObject
        {
            if (Width<Size.X)
            {
                const int Height=FMath::Max(1,FMath::RoundToInt(double(Size.Y)*Width/Size.X));
                TArray<FColor> Small;
                Small.SetNumUninitialized(Width*Height);
                FImageUtils::ImageResize(Size.X,Size.Y,Pixels,Width,Height,Small,true);
                Pixels=MoveTemp(Small);
                Size=FIntPoint(Width,Height);
            }
            for (auto& P:Pixels) P.A=255;
            const FString Name=FPaths::ConvertRelativePathToFull(FPaths::ProjectSavedDir()/TEXT("PawnWire/Shots")/(Token()+TEXT(".png")));
            TArray64<uint8> Bytes;
            FImageUtils::PNGCompressImageArray(Size.X,Size.Y,Pixels,Bytes);
            if (Bytes.IsEmpty()) return Status(TEXT("capture_encoding_failed"));
            if (!IFileManager::Get().MakeDirectory(*FPaths::GetPath(Name),true) ||
                !FFileHelper::SaveArrayToFile(Bytes,*Name)) return Status(TEXT("storage_unavailable"));
            auto R=Status(TEXT("ok"));
            R->SetStringField(TEXT("path"),Name);
            R->SetStringField(TEXT("method"),Hud ? TEXT("slate_viewport") : TEXT("slate_game_layer_muted"));
            R->SetNumberField(TEXT("width"),Size.X);
            R->SetNumberField(TEXT("height"),Size.Y);
            R->SetStringField(TEXT("utc"),FDateTime::UtcNow().ToIso8601());
            return R;
        };
        if (!Deferred) return Encode();
        *Deferred = Async(EAsyncExecution::ThreadPool, MoveTemp(Encode));
        return Status(TEXT("capture_queued"));
    }
};
}
