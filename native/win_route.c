// llama.cpp b12977 C ABI, Win64. See scripts/win-runner.sh.
typedef struct {int data[20];} Model;
typedef struct {int data[44];} Context;
typedef struct {long long data[7];} Batch;
#define API __declspec(dllimport)
API void ggml_backend_load_all_from_path(const char *);
API void llama_backend_init(void);
API Model llama_model_default_params(void);
API Context llama_context_default_params(void);
API void *llama_model_load_from_file(const char*,Model);
API void *llama_init_from_model(void*,Context);
API void *llama_model_get_vocab(void*);
API int llama_tokenize(void*,const char*,int,int*,int,_Bool,_Bool);
API Batch llama_batch_get_one(int*,int);
API int llama_decode(void*,Batch);
API float *llama_get_logits_ith(void*,int);
API void *llama_get_memory(void*);
API _Bool llama_memory_seq_rm(void*,int,int,int);
API void* GetStdHandle(int);
API int ReadFile(void*,void*,unsigned,unsigned*,void*);
API int WriteFile(void*,void*,unsigned,unsigned*,void*);
API void ExitProcess(unsigned);
API double exp(double);
static int tokens[1024];
static char text[16384];
static int readn(char* p,unsigned n){
  while(n){unsigned count=0;
    if(!ReadFile(GetStdHandle(-10),p,n,&count,0)||!count)return 0;
    n-=count;p+=count;
  }return 1;
}
static int run(void){
  ggml_backend_load_all_from_path(".");
  llama_backend_init();
  Model mp=llama_model_default_params();
  mp.data[4]=0;
  void *model=llama_model_load_from_file("../llm/qwen3-4b.gguf",mp);
  if(!model)return 3;
  Context cp=llama_context_default_params();
  cp.data[0]=cp.data[1]=1024;cp.data[7]=cp.data[8]=4;
  void *ctx=llama_init_from_model(model,cp);
  if(!ctx)return 4;
  void *vocab=llama_model_get_vocab(model);
  int labels[9];
  for(int i=0;i<9;i++){
    char c='A'+i;
    if(llama_tokenize(vocab,&c,1,&labels[i],1,0,0)!=1)return 5;
  }
  int prefix=0;
  for(;;){
    int length=0;char c;
    for(;;){
      if(!readn(&c,1))return 0;
      if(c=='\n')break;
      if(c<'0'||c>'9'||length>1638)return 6;
      length=length*10+c-'0';
    }
    if(length<1||length>16384||!readn(text,length))return 7;
    int n=llama_tokenize(vocab,text,length,tokens,1024,0,1);
    if(n<=0||n+prefix>1024)return 8;
    if(llama_decode(ctx,llama_batch_get_one(tokens,n)))return 9;
    if(!prefix){prefix=n;continue;}
    float *logits=llama_get_logits_ith(ctx,-1);
    int best=0;
    for(int i=1;i<9;i++)if(logits[labels[i]]>logits[labels[best]])best=i;
    double sum=0;
    for(int i=0;i<9;i++)sum+=exp(logits[labels[i]]-logits[labels[best]]);
    unsigned score=(unsigned)(1000000.0/sum);
    char out[11]={'A'+best,' ','0','.','0','0','0','0','0','0','\n'};
    for(int i=9;i>=2;i--)if(i!=3){out[i]='0'+score%10;score/=10;}
    if(!llama_memory_seq_rm(llama_get_memory(ctx),0,prefix,-1))return 10;
    unsigned written;
    if(!WriteFile(GetStdHandle(-11),out,11,&written,0)||written!=11)return 11;
  }
}
int _fltused=0;
void start(void){ExitProcess(run());}
