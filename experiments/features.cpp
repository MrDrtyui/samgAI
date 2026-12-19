// Offline training feature extractor. Never linked into the visitor application.
#include <llama.h>
#include <iostream>
#include <vector>
#include <string>
using namespace std;

int main(int argc, char **argv) {
    if (argc!=3) return 1;
    llama_log_set([](enum ggml_log_level,const char*,void*){},nullptr);
    ggml_backend_load_all_from_path(".");
    llama_backend_init();
    auto mp=llama_model_default_params();
    mp.n_gpu_layers=0;
    auto model=llama_model_load_from_file(argv[1],mp);
    if (!model) return 2;
    auto cp=llama_context_default_params();
    cp.n_ctx=1024;
    cp.n_batch=1024;
    cp.n_threads=cp.n_threads_batch=4;
    cp.embeddings=false;
    cp.pooling_type=LLAMA_POOLING_TYPE_NONE;
    auto ctx=llama_init_from_model(model,cp);
    if (!ctx) return 3;
    auto vocab=llama_model_get_vocab(model);
    const int width=llama_model_n_embd_out(model);
    vector<llama_token> labels;
    for (char c:string(argv[2])) {
        llama_token id;
        if (llama_tokenize(vocab,&c,1,&id,1,false,false)!=1) return 4;
        labels.push_back(id);
    }
    cout.write((char*)&width,sizeof(width));
    cout.write((char*)labels.data(),labels.size()*sizeof(llama_token));
    cout.flush();

    string line;
    int prefix=0;
    while (getline(cin,line)) {
        int length=stoi(line);
        if (length<1 || length>16384) return 5;
        string s(length,' ');
        if (!cin.read(s.data(),length)) return 6;
        vector<llama_token> t(1024);
        int n=llama_tokenize(vocab,s.data(),length,t.data(),1024,false,true);
        if (n<=0 || n+prefix>1024) return 7;
        // Only the last hidden state is needed. Avoid materializing all logits.
        if(prefix && n>1) {
           llama_set_embeddings(ctx,false);
           if(llama_decode(ctx,llama_batch_get_one(t.data(),n-1))) return 12;
           llama_set_embeddings(ctx,true);
        }
        auto batch=llama_batch_get_one(t.data()+(prefix?n-1:0),prefix?1:n);
        vector<int8_t> flags(n,1); if(prefix)batch.logits=flags.data();
        if (llama_decode(ctx,batch)) return 8;
        if (!prefix) {prefix=n; continue;}
        const float * logits=llama_get_logits_ith(ctx,-1);
        const float * h=llama_get_embeddings_ith(ctx,-1);
        if (!h || !logits) return 9;
        for (auto id:labels) cout.write((const char*)&logits[id],sizeof(float));
        cout.write((const char*)h,width*sizeof(float));
        cout.flush();
        if (!llama_memory_seq_rm(llama_get_memory(ctx),0,prefix,-1)) return 10;
    }
    llama_free(ctx);
    llama_model_free(model);
    llama_backend_free();
}
