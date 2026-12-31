#include <jni.h>
#include <pthread.h>

// Hold the class (not the Activity) for the lifetime of this process. The
// Activity registers before invoking the Wails entry point on each launch.
static JavaVM *vm;
static jclass host;
static jmethodID call;
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;

extern int pokerBlocksBack(void);

JNIEXPORT jboolean JNICALL
Java_com_wails_app_PokerHost_blocksBack(JNIEnv *env, jclass cls) {
    return pokerBlocksBack() ? JNI_TRUE : JNI_FALSE;
}

JNIEXPORT void JNICALL
Java_com_wails_app_PokerHost_register(JNIEnv *env, jclass cls) {
    pthread_mutex_lock(&lock);
    if (!host && (*env)->GetJavaVM(env, &vm) == JNI_OK) {
        call = (*env)->GetStaticMethodID(env, cls, "dispatch",
                                         "(Ljava/lang/String;Ljava/lang/String;)[B");
        if (call) host = (*env)->NewGlobalRef(env, cls);
    }
    pthread_mutex_unlock(&lock);
}

// All JNI work for a call stays on the same native thread. A byte array lets
// both sides clear the key after copying, without ever creating a key string.
int poker_call(const char *action, const char *argument, void *result, int size) {
    if (!host) return -1;
    JNIEnv *env = NULL;
    jint status = (*vm)->GetEnv(vm, (void **)&env, JNI_VERSION_1_6);
    if (status == JNI_EDETACHED) {
        if ((*vm)->AttachCurrentThread(vm, &env, NULL) != JNI_OK) return -1;
    } else if (status != JNI_OK) return -1;
    int length = -1;
    if ((*env)->PushLocalFrame(env, 4) == JNI_OK) {
        jstring op = (*env)->NewStringUTF(env, action);
        jstring arg = (*env)->NewStringUTF(env, argument);
        if (op && arg) {
            jbyteArray data = (*env)->CallStaticObjectMethod(env, host, call, op, arg);
            if (!(*env)->ExceptionCheck(env) && data) {
                jsize n = (*env)->GetArrayLength(env, data);
                if (n <= size) {
                    (*env)->GetByteArrayRegion(env, data, 0, n, result);
                    length = n;
                }
                if (n >= 32 && !(*env)->ExceptionCheck(env)) {
                    jbyte zero[32] = {0};
                    (*env)->SetByteArrayRegion(env, data, 0, 32, zero);
                }
            }
        }
        (*env)->PopLocalFrame(env, NULL);
    }
    if ((*env)->ExceptionCheck(env)) {
        (*env)->ExceptionClear(env);
        length = -1;
    }
    if (status == JNI_EDETACHED) (*vm)->DetachCurrentThread(vm);
    return length;
}
