package org.awaazledger.sandbox;

import android.Manifest;
import android.content.Intent;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.speech.tts.TextToSpeech;
import android.speech.tts.Voice;
import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;
import java.util.ArrayList;
import java.util.Locale;
import java.util.Set;

@CapacitorPlugin(
    name = "SandboxSpeech",
    permissions = @Permission(alias = "microphone", strings = Manifest.permission.RECORD_AUDIO)
)
public class SandboxSpeechPlugin extends Plugin {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Runnable timeout = () -> endRecognition(null, "No speech detected. Try again or type your goal.");
    private PluginCall recognitionCall;
    private SpeechRecognizer recognizer;
    private TextToSpeech tts;
    private boolean speechReady;
    private boolean destroyed;

    @Override
    public void load() {
        main.post(() -> {
            if (!destroyed) {
                tts = new TextToSpeech(getContext(), status -> main.post(() -> {
                    speechReady = !destroyed && status == TextToSpeech.SUCCESS;
                }));
            }
        });
    }

    private boolean canListen() {
        return Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && SpeechRecognizer.isOnDeviceRecognitionAvailable(getContext());
    }

    @PluginMethod
    public void capabilities(PluginCall call) {
        main.post(() -> call.resolve(new JSObject().put("microphone", canListen())));
    }

    @PluginMethod
    public void listen(PluginCall call) {
        main.post(() -> {
            if (destroyed || !canListen()) {
                call.reject("On-device speech recognition is unavailable. You can still type your goal.");
                return;
            }
            if (recognitionCall != null) {
                call.reject("The microphone is already in use.");
                return;
            }
            String language = call.getString("language", "en");
            if (!Set.of("en", "hi", "mr").contains(language)) {
                call.reject("Choose English, Hindi, or Marathi for speech input.");
                return;
            }
            recognitionCall = call;
            if (getPermissionState("microphone") == PermissionState.GRANTED) startRecognition(call);
            else requestPermissionForAlias("microphone", call, "microphonePermission");
        });
    }

    @PermissionCallback
    private void microphonePermission(PluginCall call) {
        main.post(() -> {
            if (recognitionCall != call) return;
            if (getPermissionState("microphone") == PermissionState.GRANTED) startRecognition(call);
            else endRecognition(null, "Microphone access was denied. You can still type your goal.");
        });
    }

    private void startRecognition(PluginCall call) {
        if (tts != null) tts.stop();
        try {
            recognizer = SpeechRecognizer.createOnDeviceSpeechRecognizer(getContext());
            recognizer.setRecognitionListener(new RecognitionListener() {
                @Override public void onReadyForSpeech(Bundle params) {}
                @Override public void onBeginningOfSpeech() {}
                @Override public void onRmsChanged(float level) {}
                @Override public void onBufferReceived(byte[] buffer) {}
                @Override public void onEndOfSpeech() {}
                @Override public void onPartialResults(Bundle results) {}
                @Override public void onEvent(int eventType, Bundle params) {}

                @Override
                public void onError(int error) {
                    if (recognitionCall != call) return;
                    String message = switch (error) {
                        case SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED, SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE ->
                            "The selected speech language is unavailable on this device. Choose another language or type your goal.";
                        case SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT ->
                            "No speech detected. Try again or type your goal.";
                        default -> "On-device speech recognition failed. Try again or type your goal.";
                    };
                    endRecognition(null, message);
                }

                @Override
                public void onResults(Bundle results) {
                    if (recognitionCall != call) return;
                    ArrayList<String> choices = results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                    String transcript = choices == null || choices.isEmpty() ? "" : choices.get(0);
                    if (transcript.trim().isEmpty()) endRecognition(null, "No speech detected. Try again or type your goal.");
                    else endRecognition(transcript, null);
                }
            });
            Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE, call.getString("language", "en") + "-IN")
                .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
                .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
            main.postDelayed(timeout, 20_000);
            recognizer.startListening(intent);
        } catch (RuntimeException error) {
            endRecognition(null, "On-device speech recognition is unavailable. You can still type your goal.");
        }
    }

    private void endRecognition(String transcript, String error) {
        main.removeCallbacks(timeout);
        PluginCall call = recognitionCall;
        recognitionCall = null;
        if (recognizer != null) {
            recognizer.destroy();
            recognizer = null;
        }
        if (call == null) return;
        if (error != null) call.reject(error);
        else call.resolve(new JSObject().put("transcript", transcript.substring(0, Math.min(500, transcript.length()))));
    }

    @PluginMethod
    public void cancel(PluginCall call) {
        main.post(() -> {
            endRecognition(null, "Microphone stopped.");
            call.resolve();
        });
    }

    @PluginMethod
    public void speak(PluginCall call) {
        main.post(() -> {
            String text = call.getString("text", "");
            if (text.trim().isEmpty() || text.length() > 1000) {
                call.reject("There is no task update available for read-aloud.");
                return;
            }
            if (recognitionCall != null) {
                call.reject("Stop the microphone before reading the update aloud.");
                return;
            }
            Voice voice = speechReady && tts != null ? englishVoice(tts.getVoices()) : null;
            if (voice == null || tts.setVoice(voice) == TextToSpeech.ERROR ||
                tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "sandbox-task-update") == TextToSpeech.ERROR) {
                call.reject("An offline English read-aloud voice is unavailable. The task update is shown on screen.");
                return;
            }
            call.resolve();
        });
    }

    private Voice englishVoice(Set<Voice> voices) {
        if (voices == null) return null;
        Voice fallback = null;
        for (Voice voice : voices) {
            Locale locale = voice.getLocale();
            Set<String> features = voice.getFeatures();
            if (voice.isNetworkConnectionRequired() || !"en".equals(locale.getLanguage()) ||
                (features != null && features.contains(TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED))) continue;
            if ("IN".equals(locale.getCountry())) return voice;
            fallback = voice;
        }
        return fallback;
    }

    @PluginMethod
    public void stop(PluginCall call) {
        main.post(() -> {
            if (tts != null) tts.stop();
            call.resolve();
        });
    }

    @Override
    protected void handleOnPause() {
        main.post(() -> {
            if (recognizer != null) endRecognition(null, "Microphone stopped when the app went into the background.");
            if (tts != null) tts.stop();
        });
    }

    @Override
    protected void handleOnDestroy() {
        main.post(() -> {
            destroyed = true;
            endRecognition(null, "Microphone stopped.");
            if (tts != null) {
                tts.stop();
                tts.shutdown();
                tts = null;
            }
        });
    }
}
