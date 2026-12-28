// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"
#include "Engine/GameViewportClient.h"
#include "Slate/SGameLayerManager.h"
#include "Widgets/SWindow.h"
#include "Layout/Children.h"
#include "Widgets/Text/STextBlock.h"
#include "Widgets/Text/SRichTextBlock.h"

class APlayerController;

namespace PawnWire
{
// The game's own Slate layer in the main viewport: what a player can read and press there.
// Not covered: widgets in the 3D world, separate windows, open dropdown lists and Canvas.
struct FLiveUI
{
    TMap<FString,TWeakPtr<SWidget>> Widgets;    // Ids from the last listing.
    int64 Serial=0;
    // In multiplayer the windows of other players may lie over this one. Then only this window is hit tested.
    bool OwnWindow=false;

    // Inspect only the game's Slate layer. Cursor state is unrelated to label visibility.
    static FObject Labels(UGameViewportClient* V)
    {
        if (!V || !V->GetGameLayerManager()) return Status(TEXT("ui_unavailable"));
        auto Root=V->GetGameLayerManager()->AsWidget();
        const auto& Base=Root->GetCachedGeometry();
        if (Base.GetLocalSize().GetMin()<=0) return Status(TEXT("ui_unavailable"));
        FValues Labels;
        int Budget=2048;
        auto Scan=[&](auto&& Self,TSharedRef<SWidget> W,int Depth,FSlateRect Clip)->void
        {
            if (--Budget<0 || !W->GetVisibility().IsVisible() || W->GetRenderOpacity()<=0) return;
            if (Depth>48 || Labels.Num()>=32) { Budget=-1; return; }
            const auto& G=W->GetCachedGeometry();
            auto Rect=G.GetRenderBoundingRect();
            FSlateRect Visible(FMath::Max(Rect.Left,Clip.Left),FMath::Max(Rect.Top,Clip.Top),
                FMath::Min(Rect.Right,Clip.Right),FMath::Min(Rect.Bottom,Clip.Bottom));
            if (Visible.Right<=Visible.Left || Visible.Bottom<=Visible.Top) return;
            FString Text;
            if (W->GetType()==TEXT("STextBlock"))
                Text=StaticCastSharedRef<STextBlock>(W)->GetText().ToString();
            else if (W->GetType()==TEXT("SRichTextBlock"))
                Text=StaticCastSharedRef<SRichTextBlock>(W)->GetText().ToString();
            if (!Text.IsEmpty())
            {
                auto Row=MakeShared<FJsonObject>();
                Row->SetStringField(TEXT("text"),Text.Left(160));
                const FVector2D Pos=Base.AbsoluteToLocal(G.LocalToAbsolute(G.GetLocalSize()*.5f));
                Row->SetNumberField(TEXT("x"),FMath::RoundToInt(Pos.X));
                Row->SetNumberField(TEXT("y"),FMath::RoundToInt(Pos.Y));
                Labels.Add(MakeShared<FJsonValueObject>(Row));
                return;
            }
            auto* C=W->GetChildren();
            for (int I=0; C && Budget>=0 && I<C->Num(); ++I) Self(Self,C->GetChildAt(I),Depth+1,Visible);
        };
        Scan(Scan,Root,0,Base.GetRenderBoundingRect());
        auto R=Status(TEXT("ok"));
        R->SetStringField(TEXT("coverage"),TEXT("game_layer_STextBlock_SRichTextBlock"));
        R->SetBoolField(TEXT("canvas_observed"),false);
        if (Labels.IsEmpty() || Budget<0) R->SetStringField(TEXT("fallback"),TEXT("viewport_capture_if_authorized"));
        R->SetArrayField(TEXT("labels"),Labels);
        R->SetBoolField(TEXT("truncated"),Budget<0);
        return R;
    }

    // Every interactive widget. With Private set, only buttons keep their text.
    FObject List(UGameViewportClient* V,bool Private);

    // What a listing would say now, to tell whether an action changed it. Never leaves the process.
    static FString Signature(UGameViewportClient* V,bool Own=false);

    // click, type, scroll or key. Acted is the widget that received it, for a look afterwards.
    // A click answers "scrolling" after asking a scroll box to show Acted. Call again with it as Scrolled.
    FObject Act(UGameViewportClient* V,APlayerController* PC,const FObject& Q,TWeakPtr<SWidget>& Acted,
        const TSharedPtr<SWidget>& Scrolled={});

    // Target is an id from the last listing, or the label or name of one enabled widget.
    FObject Click(UGameViewportClient* V,APlayerController* PC,const FString& Target,
        TOptional<double> At={},TWeakPtr<SWidget>* Acted=nullptr,bool Private=false,
        const TSharedPtr<SWidget>& Scrolled={});

    // One widget as it stands now, or null when it is gone.
    static FObject Row(UGameViewportClient* V,const TWeakPtr<SWidget>& Widget,bool Private,bool Own=false);
};
}
