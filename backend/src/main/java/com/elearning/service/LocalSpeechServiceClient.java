package com.elearning.service;

import com.elearning.config.LocalSpeechConfig;
import com.elearning.dto.response.PronunciationAssessmentResponse;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Service;
import org.springframework.util.LinkedMultiValueMap;
import org.springframework.util.MultiValueMap;
import org.springframework.web.client.HttpStatusCodeException;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestTemplate;

import java.util.Map;

/**
 * HTTP client for communicating with the local Python Speech & Tone Assessment Microservice.
 * Runs 100% locally on http://127.0.0.1:8000 without external cloud dependencies.
 */
@Service
public class LocalSpeechServiceClient {

    private static final Logger log = LoggerFactory.getLogger(LocalSpeechServiceClient.class);

    private final LocalSpeechConfig localSpeechConfig;
    private final RestTemplate restTemplate;
    private final ObjectMapper objectMapper;

    private int maxAttempts = 3;
    private long backoffMs = 2000L;
    private static final long MAX_TOTAL_WAIT_MS = 48000L;

    @Autowired
    public LocalSpeechServiceClient(LocalSpeechConfig localSpeechConfig, ObjectMapper objectMapper) {
        this.localSpeechConfig = localSpeechConfig;
        this.objectMapper = objectMapper;

        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(localSpeechConfig.getConnectTimeoutMs());
        factory.setReadTimeout(localSpeechConfig.getReadTimeoutMs());
        this.restTemplate = new RestTemplate(factory);
    }

    public LocalSpeechServiceClient(LocalSpeechConfig localSpeechConfig, ObjectMapper objectMapper, RestTemplate restTemplate) {
        this.localSpeechConfig = localSpeechConfig;
        this.objectMapper = objectMapper;
        this.restTemplate = restTemplate;
    }

    public void setMaxAttempts(int maxAttempts) {
        this.maxAttempts = maxAttempts;
    }

    public void setBackoffMs(long backoffMs) {
        this.backoffMs = backoffMs;
    }

    /**
     * Checks if the local speech microservice is up and responding.
     */
    public boolean isAvailable() {
        return getHealthDetails() != null;
    }

    /**
     * Fetches the /health metadata payload from the speech microservice, or null if disabled/unavailable.
     */
    @SuppressWarnings("unchecked")
    public Map<String, Object> getHealthDetails() {
        if (!localSpeechConfig.isEnabled()) {
            return null;
        }
        try {
            String healthUrl = localSpeechConfig.getBaseUrl() + "/health";
            HttpHeaders headers = new HttpHeaders();
            String token = localSpeechConfig.getInternalToken();
            if (token != null && !token.isEmpty()) {
                headers.set("X-Internal-Token", token);
            }
            HttpEntity<?> requestEntity = new HttpEntity<>(headers);
            ResponseEntity<Map> response = restTemplate.exchange(
                    healthUrl,
                    HttpMethod.GET,
                    requestEntity,
                    Map.class
            );
            if (response.getStatusCode().is2xxSuccessful()) {
                return response.getBody() != null ? response.getBody() : java.util.Collections.emptyMap();
            }
            return null;
        } catch (Exception e) {
            log.debug("Local speech service health check failed at {}: {}", localSpeechConfig.getBaseUrl(), e.getMessage());
            return null;
        }
    }

    /**
     * Sends user audio to local Python microservice for ASR & Tone assessment.
     * Implements bounded retries and cold-start fallback when the service is waking up.
     */
    public PronunciationAssessmentResponse assessPronunciation(
            byte[] audioBytes,
            String mimeType,
            String targetHanzi,
            String targetPinyin,
            String meaningHanViet) {

        String evaluateUrl = localSpeechConfig.getBaseUrl() + "/evaluate-reading";
        boolean coldStartSuspected = false;
        long startTime = System.currentTimeMillis();

        for (int attempt = 1; attempt <= maxAttempts; attempt++) {
            if (attempt > 1 && backoffMs > 0) {
                long elapsed = System.currentTimeMillis() - startTime;
                if (elapsed + backoffMs >= MAX_TOTAL_WAIT_MS) {
                    log.warn("Total elapsed time ({}ms) approaching 50s limit before backoff. Halting retries to return coldStartWakingUp.", elapsed);
                    coldStartSuspected = true;
                    break;
                }
                try {
                    log.info("Backing off {}ms before attempt {}/{} to reach speech service at {}",
                            backoffMs, attempt, maxAttempts, evaluateUrl);
                    Thread.sleep(backoffMs);
                } catch (InterruptedException ie) {
                    Thread.currentThread().interrupt();
                    return PronunciationAssessmentResponse.error(
                            targetHanzi,
                            targetPinyin,
                            "Yêu cầu bị gián đoạn trong khi chờ hệ thống phân tích phát âm."
                    );
                }
            }

            try {
                HttpHeaders headers = new HttpHeaders();
                headers.setContentType(MediaType.MULTIPART_FORM_DATA);
                String token = localSpeechConfig.getInternalToken();
                if (token != null && !token.isEmpty()) {
                    headers.set("X-Internal-Token", token);
                }

                MultiValueMap<String, Object> body = new LinkedMultiValueMap<>();

                String lowerMime = mimeType != null ? mimeType.toLowerCase() : "";
                String ext = "webm";
                if (lowerMime.contains("wav")) {
                    ext = "wav";
                } else if (lowerMime.contains("mp4") || lowerMime.contains("m4a")) {
                    ext = "mp4";
                } else if (lowerMime.contains("ogg")) {
                    ext = "ogg";
                } else if (lowerMime.contains("mpeg") || lowerMime.contains("mp3")) {
                    ext = "mp3";
                } else if (lowerMime.contains("aac")) {
                    ext = "aac";
                } else if (lowerMime.contains("flac")) {
                    ext = "flac";
                }
                String filename = "reading." + ext;
                ByteArrayResource audioResource = new ByteArrayResource(audioBytes) {
                    @Override
                    public String getFilename() {
                        return filename;
                    }
                };

                body.add("audio", audioResource);
                body.add("target_hanzi", targetHanzi);
                body.add("target_pinyin", targetPinyin != null ? targetPinyin : "");
                body.add("target_meaning", meaningHanViet != null ? meaningHanViet : "");

                HttpEntity<MultiValueMap<String, Object>> requestEntity = new HttpEntity<>(body, headers);

                ResponseEntity<PronunciationAssessmentResponse> response = restTemplate.exchange(
                        evaluateUrl,
                        HttpMethod.POST,
                        requestEntity,
                        PronunciationAssessmentResponse.class
                );

                if (response.getStatusCode().is2xxSuccessful() && response.getBody() != null) {
                    return response.getBody();
                } else {
                    return PronunciationAssessmentResponse.error(
                            targetHanzi,
                            targetPinyin,
                            "Hệ thống phân tích phát âm phản hồi mã lỗi: " + response.getStatusCode()
                    );
                }
            } catch (HttpStatusCodeException e) {
                int statusCode = e.getStatusCode().value();
                log.warn("Speech service HTTP {} on attempt {}/{} at {}: {}",
                        statusCode, attempt, maxAttempts, evaluateUrl, e.getMessage());

                if (statusCode == 502 || statusCode == 503 || statusCode == 504) {
                    coldStartSuspected = true;
                    long elapsed = System.currentTimeMillis() - startTime;
                    if (attempt < maxAttempts && elapsed < 25000L) {
                        continue;
                    } else {
                        break;
                    }
                } else {
                    // Non-cold-start error (e.g. 401 Unauthorized, 400 Bad Request, 500)
                    return PronunciationAssessmentResponse.error(
                            targetHanzi,
                            targetPinyin,
                            "Hệ thống phân tích phát âm phản hồi mã lỗi: " + statusCode
                    );
                }
            } catch (ResourceAccessException e) {
                log.warn("Network/timeout error reaching speech service on attempt {}/{} at {}: {}",
                        attempt, maxAttempts, evaluateUrl, e.getMessage());
                coldStartSuspected = true;
                long elapsed = System.currentTimeMillis() - startTime;
                if (attempt < maxAttempts && elapsed < 25000L) {
                    continue;
                } else {
                    break;
                }
            } catch (RestClientException e) {
                log.warn("RestClientException reaching speech service on attempt {}/{} at {}: {}",
                        attempt, maxAttempts, evaluateUrl, e.getMessage());
                long elapsed = System.currentTimeMillis() - startTime;
                if (attempt < maxAttempts && elapsed < 25000L) {
                    continue;
                }
                return PronunciationAssessmentResponse.engineUnavailable(targetHanzi, targetPinyin);
            } catch (Exception e) {
                log.error("Unexpected error calling local speech service: {}", e.getMessage(), e);
                return PronunciationAssessmentResponse.error(
                        targetHanzi,
                        targetPinyin,
                        "Lỗi khi xử lý qua hệ thống phân tích phát âm cục bộ: " + e.getMessage()
                );
            }
        }

        if (coldStartSuspected) {
            log.warn("Connection/retry attempts exhausted for speech service at {}. Returning coldStartWakingUp.", evaluateUrl);
            return PronunciationAssessmentResponse.coldStartWakingUp(targetHanzi, targetPinyin);
        }

        return PronunciationAssessmentResponse.engineUnavailable(targetHanzi, targetPinyin);
    }
}
