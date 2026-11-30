#ifndef FIELD_HINTS_H
#define FIELD_HINTS_H

// Soft 4-RoSy direction hints (e.g. exported from Blender grease pencil strokes).
//
// File format (text, one sample per line, '#' starts a comment):
//     x y z dx dy dz w
// position (x,y,z) in the same space as the input mesh, tangent direction
// (dx,dy,dz) (need not be normalised, need not lie in the surface plane) and
// strength w in [0,1].  Direction sign is irrelevant (4-RoSy).

#include <vector>
#include <string>
#include <fstream>
#include <sstream>
#include <iostream>
#include <algorithm>
#include <queue>
#include <unordered_set>
#include <cmath>
#include <vcg/complex/complex.h>
#include <vcg/space/index/grid_static_ptr.h>
#include <vcg/complex/algorithms/closest.h>

template <class ScalarType>
struct FieldHintSample
{
    double p[3];
    double d[3];
    double w;
};

inline bool LoadFieldHints(const std::string &filename,
                           std::vector<FieldHintSample<double> > &out)
{
    std::ifstream in(filename.c_str());
    if (!in.good()) return false;
    std::string line;
    while (std::getline(in,line))
    {
        size_t c=line.find('#');
        if (c!=std::string::npos) line=line.substr(0,c);
        std::istringstream ss(line);
        FieldHintSample<double> s;
        if (!(ss>>s.p[0]>>s.p[1]>>s.p[2]>>s.d[0]>>s.d[1]>>s.d[2]>>s.w)) continue;
        s.w=std::min(1.0,std::max(0.0,s.w));
        if (s.w<=0) continue;
        out.push_back(s);
    }
    return true;
}

// Maps position-based hint samples onto the (remeshed) triangle mesh and
// fills Param.SoftHints. Each sample affects every face whose barycenter is
// within radius_edges * averageEdgeLength of the sample (reached by
// face-adjacency walk), with a smooth falloff. If several samples hit the same
// face, the one with the largest resulting weight wins.
// Requires FF topology and per-face normals to be up to date.
template <class MeshType, class ParamType>
size_t ApplyFieldHints(MeshType &mesh,
                       const std::vector<FieldHintSample<double> > &samples,
                       ParamType &Param,
                       double radius_edges)
{
    typedef typename MeshType::ScalarType ScalarType;
    typedef typename MeshType::CoordType CoordType;
    typedef typename MeshType::FaceType FaceType;

    Param.SoftHints.clear();
    if (samples.empty() || mesh.fn==0) return 0;

    double avgEdge=0;
    size_t cnt=0;
    for (size_t i=0;i<mesh.face.size();i++)
    {
        if (mesh.face[i].IsD()) continue;
        for (int j=0;j<3;j++)
        {
            avgEdge+=(mesh.face[i].P0(j)-mesh.face[i].P1(j)).Norm();
            cnt++;
        }
    }
    avgEdge/=std::max<size_t>(cnt,1);
    const double R=std::max(1e-9,radius_edges*avgEdge);

    vcg::tri::UpdateBounding<MeshType>::Box(mesh);
    vcg::GridStaticPtr<FaceType,ScalarType> grid;
    grid.Set(mesh.face.begin(),mesh.face.end());

    std::vector<double> best(mesh.face.size(),0.0);
    std::vector<CoordType> bestDir(mesh.face.size());

    for (size_t s=0;s<samples.size();s++)
    {
        CoordType p((ScalarType)samples[s].p[0],(ScalarType)samples[s].p[1],(ScalarType)samples[s].p[2]);
        CoordType d((ScalarType)samples[s].d[0],(ScalarType)samples[s].d[1],(ScalarType)samples[s].d[2]);
        if (d.Norm()<1e-12) continue;
        d.Normalize();

        ScalarType dist;
        CoordType closest;
        // search no further than the hint radius
        FaceType *f0=vcg::tri::GetClosestFaceBase(mesh,grid,p,(ScalarType)R,dist,closest);
        if (f0==NULL) continue;

        std::queue<FaceType*> q;
        std::unordered_set<FaceType*> seen;
        q.push(f0);
        seen.insert(f0);
        while (!q.empty())
        {
            FaceType *f=q.front();
            q.pop();
            CoordType bc=vcg::Barycenter(*f);
            double dd=(bc-p).Norm();
            if (dd>R) continue;

            double t=dd/R;
            double fall=(1.0-t*t);
            fall*=fall;
            double w=samples[s].w*fall;

            size_t fi=vcg::tri::Index(mesh,f);
            CoordType n=f->N();
            n.Normalize();
            CoordType dir=d-n*(d*n);
            if (dir.Norm()>1e-6 && w>best[fi])
            {
                dir.Normalize();
                best[fi]=w;
                bestDir[fi]=dir;
            }

            for (int e=0;e<3;e++)
            {
                FaceType *nf=f->FFp(e);
                if (nf==NULL || nf==f) continue;
                if (seen.insert(nf).second) q.push(nf);
            }
        }
    }

    for (size_t i=0;i<best.size();i++)
    {
        if (best[i]<=0) continue;
        typename ParamType::SoftHint h;
        h.face=(int)i;
        h.dir=bestDir[i];
        h.weight=(typename MeshType::ScalarType)best[i];
        Param.SoftHints.push_back(h);
    }
    std::cout<<"[hints] "<<samples.size()<<" samples -> "<<Param.SoftHints.size()
             <<" constrained faces (radius "<<R<<")"<<std::endl;
    return Param.SoftHints.size();
}

#endif // FIELD_HINTS_H
