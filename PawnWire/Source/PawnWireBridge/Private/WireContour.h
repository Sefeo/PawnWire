// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "Traversal.h"

namespace PawnWire
{
constexpr int WireGrid=128;

// UV uses a two-cell border. Stop on bad triangles or excessive overdraw.
template<class Visitor>
bool RasterWire(const TArray<FVector2D>& UV,const TArray<int32>& Faces,Visitor Visit)
{
    constexpr int N=WireGrid;
    if (Faces.IsEmpty() || Faces.Num()%3) return false;
    int Budget=1000000;
    for (int I=0; I<Faces.Num(); I+=3)
    {
        for (int K=0; K<3; ++K) if (!UV.IsValidIndex(Faces[I+K])) return false;
        const auto A=UV[Faces[I]], B=UV[Faces[I+1]], C=UV[Faces[I+2]];
        auto Edge=[](FVector2D U,FVector2D V,FVector2D P){return (V-U)^(P-U);};
        const double Area=Edge(A,B,C);
        if (FMath::Abs(Area)<1.e-8) continue;
        const double Sign=Area>0 ? 1. : -1.;
        int X0=int(FMath::Min3(A.X,B.X,C.X)), X1=int(FMath::Max3(A.X,B.X,C.X));
        int Y0=int(FMath::Min3(A.Y,B.Y,C.Y)), Y1=int(FMath::Max3(A.Y,B.Y,C.Y));
        Budget-=(X1-X0+1)*(Y1-Y0+1);
        if (Budget<0 || X0<0 || Y0<0 || X1>=N || Y1>=N) return false;
        for (int Y=Y0; Y<=Y1; ++Y)
            for (int X=X0; X<=X1; ++X)
            {
                const FVector2D P(X+.5,Y+.5);
                if (Sign*Edge(A,B,P)>=-1.e-8 && Sign*Edge(B,C,P)>=-1.e-8 && Sign*Edge(C,A,P)>=-1.e-8)
                    Visit(Y*N+X,I,Edge(B,C,P)/Area,Edge(C,A,P)/Area);
            }
    }
    return true;
}

// Geometry coverage only. Bounded work, no renderer access or visibility claims.
inline void MeasureWireContour(const TArray<FVector>& Points,const TArray<int32>& Faces,
                               const FBox2D& Box,const FObject& R,bool Vertical)
{
    R->SetStringField(TEXT("contour_quality"),TEXT("unavailable"));
    if (Faces.IsEmpty() || Faces.Num()%3 || Box.GetSize().GetMin()<.01) return;
    constexpr int N=WireGrid;
    const int Last=FMath::RoundToInt((Vertical ? Box.GetSize().Y : Box.GetSize().X)*(N-4)/Box.GetSize().GetMax())+1;
    const double Scale=(N-4)/Box.GetSize().GetMax();
    if (Scale*Box.GetSize().GetMin()<5) return;
    TArray<FVector2D> UV;
    for (const auto& P:Points)
    {
        const auto V=(FVector2D(P.Y,P.Z)-Box.Min)*Scale+FVector2D(2,2);
        UV.Add(Vertical ? FVector2D(V.Y,V.X) : V);
    }
    TArray<uint8> Mask;
    Mask.SetNumZeroed(N*N);
    if (!RasterWire(UV,Faces,[&](int Cell,int,double,double){ Mask[Cell]=1; })) return;
    TArray<int> Queue;
    int Holes=0, Regions=0;
    for (int I=0; I<N*N; ++I)
    {
        const uint8 Value=Mask[I];
        if (Value>=2) continue;
        Queue.Reset();
        Queue.Add(I);
        Mask[I]+=2;
        for (int J=0; J<Queue.Num(); ++J)
        {
            const int P=Queue[J];
            for (int D:{-1,1,-N,N})
            {
                const int K=P+D;
                if (Mask.IsValidIndex(K) && FMath::Abs(P%N-K%N)<=1 && Mask[K]==Value)
                {
                    Mask[K]+=2;
                    Queue.Add(K);
                }
            }
        }
        if (Value) ++Regions;
        else if (I!=0) ++Holes;
    }
    if (!Regions) return;
    R->SetStringField(TEXT("contour_quality"),TEXT("projected_mask"));
    R->SetNumberField(TEXT("contour_cell_cm"),1./Scale);
    R->SetNumberField(TEXT("holes"),Holes);
    R->SetNumberField(TEXT("regions"),Regions);
    if (Regions!=1 || Holes || Last<24) return;
    // Estimate cap chord and opening from two transverse slices. Reject split ends.
    for (int Side=0; Side<2; ++Side)
    {
        int Low[2]={N,N}, High[2]={-1,-1};
        bool Valid=true;
        for (int J=0; J<2; ++J)
        {
            int X=2+J*10;
            if (Side) X=Last-J*10;
            for (int Y=0; Y<N; ++Y)
                if (Mask[Y*N+X]==3)
                {
                    if (High[J]>=0 && High[J]+1!=Y) Valid=false;
                    Low[J]=FMath::Min(Low[J],Y);
                    High[J]=Y;
                }
            if (High[J]<0) Valid=false;
        }
        if (!Valid) continue;
        const double Angle=FMath::Atan2(double(High[1]-High[0]),10.)-FMath::Atan2(double(Low[1]-Low[0]),10.);
        R->SetNumberField(Side ? TEXT("end1_cap") : TEXT("end0_cap"),(High[0]-Low[0]+1)/Scale);
        R->SetNumberField(Side ? TEXT("end1_angle") : TEXT("end0_angle"),FMath::RadiansToDegrees(Angle));
    }
}
}
