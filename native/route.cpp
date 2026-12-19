// One constrained token per request. No HTTP, visitor text on stdin only.
#include "llama.h"
#include <iostream>
#include <vector>
#include <string>
#include <cmath>
#include <algorithm>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
using namespace std;
int main(int argc,char **argv) {
#ifdef _WIN32
    _setmode(_fileno(stdin),_O_BINARY);
#endif
    if (argc!=3) return 2;
    llama_log_set([](enum ggml_log_level,const char*,void*){},nullptr);
    ggml_backend_load_all_from_path(".");
    llama_backend_init();
    auto mp=llama_model_default_params();
    mp.n_gpu_layers=0;
    auto model=llama_model_load_from_file(argv[1],mp);
    if (!model) return 3;
    auto cp=llama_context_default_params();
    cp.n_ctx=1024; cp.n_batch=1024; cp.n_threads=cp.n_threads_batch=4;
    auto ctx=llama_init_from_model(model,cp);
    if (!ctx) return 4;
    auto vocab=llama_model_get_vocab(model);
    vector<llama_token> labels;
    string alphabet(argv[2]);
    for(auto &c:alphabet) {
        llama_token token;
        if (llama_tokenize(vocab,&c,1,&token,1,false,false)!=1) return 5;
        labels.push_back(token);
    }
    string line;
    int prefix=0;
    while (getline(cin,line)) {
        int length=stoi(line);
        if(length<1 || length>16384) return 6;
        string s(length,' ');
        if(!cin.read(s.data(),length)) return 7;
        vector<llama_token> t(1024);
        int n=llama_tokenize(vocab,s.data(),length,t.data(),1024,false,true);
        if(n<=0 || n+prefix>1024) return 8;
        if(llama_decode(ctx,llama_batch_get_one(t.data(),n))) return 9;
        if(!prefix) {prefix=n; continue;}
        const float * logits=llama_get_logits_ith(ctx,-1);
        vector<float> scores;
        for(auto id:labels) scores.push_back(logits[id]);
        auto best=max_element(scores.begin(),scores.end());
        double z=0;
        for(float x:scores) z+=exp(x-*best);
        if(!llama_memory_seq_rm(llama_get_memory(ctx),0,prefix,-1)) return 10;
        cout<<alphabet[best-scores.begin()]<<" "<<1/z<<endl;
    }
    llama_free(ctx); llama_model_free(model); llama_backend_free();
}
