/**
 * =============================================================================
 * UNIT TEST SUITE: SRS READING ROOM & CHAO 5-SCALE TONE SANDHI ASSESSMENT
 * Module: tests/frontend/unit/srs/srs-skill-reading.test.mjs
 *
 * Verifies:
 * - Storage key isolation (STORAGE_KEY_READING = 'HOC_HAN_NGU_READING_PROGRESS').
 * - URL & mode resolution (?mode=reading, ?skill=READING, ?cardType=READING).
 * - SrsReviewController Reading Room lifecycle & 5 distinct states (A, B, C, D, E).
 * - Reading error card and state machine feedback.
 * - Microphone MediaStream resource cleanup and zero-storage audio policy.
 * - Rating buttons [1]-[4] and shortcut isolation in Reading mode.
 * - Format constituent radicals presentation and truthfulness contract.
 * =============================================================================
 */

import { test, describe, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

// Mock localStorage for Node test environment
if (typeof globalThis.localStorage === 'undefined') {
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
    clear: () => store.clear()
  };
}

// Mock DOM factory for Node test environment
function makeEl(tag = 'div') {
  const classes = new Set();
  const attrs = new Map();
  const children = [];
  const listeners = {};
  const elObj = {
    tagName: tag.toUpperCase(),
    id: '',
    children,
    value: '',
    disabled: false,
    textContent: '',
    style: {},
    focus: () => {},
    blur: () => {},
    get className() {
      return Array.from(classes).join(' ');
    },
    set className(val) {
      classes.clear();
      if (typeof val === 'string') {
        val.split(/\s+/).filter(Boolean).forEach(c => classes.add(c));
      }
    },
    classList: {
      add: (...cls) => cls.forEach(c => classes.add(c)),
      remove: (...cls) => cls.forEach(c => classes.delete(c)),
      toggle: (c, force) => {
        if (force === undefined) {
          classes.has(c) ? classes.delete(c) : classes.add(c);
        } else if (force) {
          classes.add(c);
        } else {
          classes.delete(c);
        }
      },
      contains: (c) => classes.has(c)
    },
    setAttribute: (k, v) => {
      attrs.set(k, String(v));
      if (k === 'id') elObj.id = String(v);
    },
    getAttribute: (k) => attrs.get(k) ?? null,
    removeAttribute: (k) => attrs.delete(k),
    addEventListener: (event, fn) => {
      if (!listeners[event]) listeners[event] = [];
      listeners[event].push(fn);
    },
    removeEventListener: (event, fn) => {
      if (listeners[event]) {
        listeners[event] = listeners[event].filter(l => l !== fn);
      }
    },
    dispatchEvent: (e) => {
      const fns = listeners[e.type] || [];
      fns.forEach(fn => fn(e));
    },
    replaceChildren: (...newChildren) => {
      children.length = 0;
      if (newChildren.length > 0) children.push(...newChildren);
    },
    appendChild: (ch) => {
      children.push(ch);
      return ch;
    },
    removeChild: (ch) => {
      const idx = children.indexOf(ch);
      if (idx !== -1) children.splice(idx, 1);
      return ch;
    },
    querySelectorAll: (sel) => {
      const results = [];
      function traverse(node) {
        if (sel.startsWith('.') && node.classList && node.classList.contains(sel.slice(1))) {
          results.push(node);
        }
        for (const child of node.children) traverse(child);
      }
      traverse(elObj);
      return results;
    },
    querySelector: (sel) => elObj.querySelectorAll(sel)[0] || null
  };
  return elObj;
}

if (typeof global.document === 'undefined') {
  global.document = {
    body: makeEl('body'),
    createElement: (tag) => makeEl(tag),
    getElementById: () => null,
    querySelector: () => null,
    querySelectorAll: () => []
  };
} else if (typeof global.document.createElement !== 'function') {
  global.document.createElement = (tag) => makeEl(tag);
}

// Import module under test
import {
  STORAGE_KEY_FLASHCARD,
  STORAGE_KEY_WRITING,
  STORAGE_KEY_LISTENING,
  STORAGE_KEY_READING,
  getProgress,
  saveProgress,
  formatConstituentRadicalsText,
  SrsReviewController
} from '../../../../frontend/js/pages/srs-review-page.js';

describe('SRS Reading Room & AI Assessment Tests', () => {

  beforeEach(() => {
    globalThis.localStorage.clear();
  });

  describe('1. Storage Key Isolation Contract', () => {
    test('defines unique and distinct STORAGE_KEY_READING constant', () => {
      assert.strictEqual(STORAGE_KEY_READING, 'HOC_HAN_NGU_READING_PROGRESS');
      assert.notStrictEqual(STORAGE_KEY_READING, STORAGE_KEY_FLASHCARD);
      assert.notStrictEqual(STORAGE_KEY_READING, STORAGE_KEY_WRITING);
      assert.notStrictEqual(STORAGE_KEY_READING, STORAGE_KEY_LISTENING);
    });

    test('getProgress and saveProgress correctly isolate reading progress', () => {
      saveProgress('reading', { radicals50: { lastIndex: 5, completed: true } });

      const readingProgress = getProgress('reading');
      assert.deepStrictEqual(readingProgress, { radicals50: { lastIndex: 5, completed: true } });

      const flashcardProgress = getProgress('flashcard');
      const writingProgress = getProgress('writing');
      const listeningProgress = getProgress('listening');

      assert.deepStrictEqual(flashcardProgress, {});
      assert.deepStrictEqual(writingProgress, {});
      assert.deepStrictEqual(listeningProgress, {});
    });
  });

  describe('2. Constituent Radicals Presentation Contract', () => {
    test('returns unverified fallback text when radicals array is empty or null', () => {
      assert.strictEqual(formatConstituentRadicalsText(null, '学'), 'Chưa có dữ liệu bộ thủ đã xác minh');
      assert.strictEqual(formatConstituentRadicalsText([], '学'), 'Chưa có dữ liệu bộ thủ đã xác minh');
      assert.strictEqual(formatConstituentRadicalsText(undefined, '学'), 'Chưa có dữ liệu bộ thủ đã xác minh');
    });

    test('formats single-character word with constituent radicals separated by commas', () => {
      const radicals = [
        { character: '子', meaningHanViet: 'Tử' },
        { character: '冖', meaningHanViet: 'Mịch' }
      ];
      const result = formatConstituentRadicalsText(radicals, '学');
      assert.strictEqual(result, '子 (Tử), 冖 (Mịch)');
    });

    test('formats multi-character word with character attribution prefix', () => {
      const radicals = [
        { hanziChar: '学', character: '子', meaningHanViet: 'Tử' },
        { hanziChar: '生', character: '生', meaningHanViet: 'Sinh' }
      ];
      const result = formatConstituentRadicalsText(radicals, '学生');
      assert.strictEqual(result, '学: 子 (Tử), 生: 生 (Sinh)');
    });
  });

  describe('3. Reading Room UI States & Controller Lifecycle', () => {
    let controller;
    let mockDom;

    beforeEach(() => {
      controller = new SrsReviewController();

      mockDom = {
        readingRoom: makeEl('div'),
        readingRoomBadge: makeEl('span'),
        readingPrivacyNotice: makeEl('div'),
        btnDismissPrivacyNotice: makeEl('button'),
        readingCardTypeBadge: makeEl('span'),
        readingPromptHanzi: makeEl('div'),
        btnReadingSampleAudio: makeEl('button'),
        readingAnswerRevealArea: makeEl('div'),
        btnReadingTogglePinyin: makeEl('button'),
        readingPinyinMeaningBox: makeEl('div'),
        readingPromptPinyin: makeEl('div'),
        readingPromptHanViet: makeEl('span'),
        readingPromptMeaning: makeEl('span'),
        readingStateReady: makeEl('div'),
        btnReadingStartRecord: makeEl('button'),
        readingStateRecording: makeEl('div'),
        readingRecordDuration: makeEl('span'),
        btnReadingStopRecord: makeEl('button'),
        btnReadingCancelRecord: makeEl('button'),
        readingStateAnalyzing: makeEl('div'),
        readingStateResult: makeEl('div'),
        readingOverallScoreBadge: makeEl('span'),
        readingConfidenceBadge: makeEl('span'),
        readingRecognizedText: makeEl('span'),
        readingResultSummary: makeEl('div'),
        readingComponentsWrapper: makeEl('div'),
        readingInitialsFeedback: makeEl('div'),
        readingFinalsFeedback: makeEl('div'),
        readingTonesFeedback: makeEl('div'),
        readingRetryAdvice: makeEl('div'),
        btnReadingPlayUserAudio: makeEl('button'),
        btnReadingPlaySampleAgain: makeEl('button'),
        btnReadingRecordAgain: makeEl('button'),
        readingStateError: makeEl('div'),
        readingErrorTitle: makeEl('div'),
        readingErrorMessage: makeEl('div'),
        readingErrorAdvice: makeEl('div'),
        btnReadingTryAgain: makeEl('button'),
        btnReadingSkipOnError: makeEl('button'),
        readingNextContainer: makeEl('div'),
        btnReadingNext: makeEl('button'),
        flashcardContainer: makeEl('div'),
        ratingSection: makeEl('section'),
        writingRoom: makeEl('div'),
        listeningRoom: makeEl('div')
      };

      controller.dom = mockDom;
      controller.activeMode = 'reading';
    });

    test('setReadingState toggles active state box correctly among States A to E', () => {
      controller.setReadingState('ready');
      assert.strictEqual(mockDom.readingStateReady.classList.contains('d-none'), false);
      assert.strictEqual(mockDom.readingStateRecording.classList.contains('d-none'), true);
      assert.strictEqual(mockDom.readingStateAnalyzing.classList.contains('d-none'), true);
      assert.strictEqual(mockDom.readingStateResult.classList.contains('d-none'), true);
      assert.strictEqual(mockDom.readingStateError.classList.contains('d-none'), true);

      controller.setReadingState('recording');
      assert.strictEqual(mockDom.readingStateReady.classList.contains('d-none'), true);
      assert.strictEqual(mockDom.readingStateRecording.classList.contains('d-none'), false);

      controller.setReadingState('analyzing');
      assert.strictEqual(mockDom.readingStateRecording.classList.contains('d-none'), true);
      assert.strictEqual(mockDom.readingStateAnalyzing.classList.contains('d-none'), false);

      controller.setReadingState('result');
      assert.strictEqual(mockDom.readingStateAnalyzing.classList.contains('d-none'), true);
      assert.strictEqual(mockDom.readingStateResult.classList.contains('d-none'), false);

      controller.setReadingState('error');
      assert.strictEqual(mockDom.readingStateResult.classList.contains('d-none'), true);
      assert.strictEqual(mockDom.readingStateError.classList.contains('d-none'), false);
    });

    test('renderReadingRoomCard populates State A (Ready) correctly', async () => {
      const card = {
        itemType: 'VOCABULARY',
        itemId: 101,
        hanzi: '学',
        pinyin: 'xué',
        meaningHanViet: 'Học',
        meaningVi: 'Học tập; nghiên cứu'
      };

      await controller.renderReadingRoomCard(card);

      assert.strictEqual(mockDom.readingPromptHanzi.textContent, '学');
      assert.strictEqual(mockDom.readingPromptPinyin.textContent, 'xué');
      assert.strictEqual(mockDom.readingPromptMeaning.textContent, 'Học tập; nghiên cứu');
      assert.strictEqual(mockDom.readingStateReady.classList.contains('d-none'), false);
      assert.strictEqual(mockDom.readingPinyinMeaningBox.classList.contains('d-none'), true);
      assert.strictEqual(mockDom.btnReadingNext.classList.contains('writing-next-hidden'), true);
      assert.strictEqual(controller.hasCompletedReadingForCurrentCard, false);
    });

    test('handleAssessmentResponse displays State D (Scored) with truthful breakdown', () => {
      const card = { itemId: 101, hanzi: '学', pinyin: 'xué' };
      const apiResponse = {
        status: 'SCORED',
        overallScore: 88,
        confidence: 'HIGH',
        recognizedText: '学',
        summaryVi: 'Phát âm chuẩn xác thanh mẫu x và vận mẫu ue.',
        components: {
          initials: 'Thanh mẫu x- phát âm chuẩn mặt lưỡi.',
          finals: 'Vận mẫu -ué phát âm tròn môi đúng.',
          tones: 'Thanh 2 (thanh sắc) lên giọng chuẩn.'
        },
        retryAdvice: 'Hãy giữ vững tốc độ này ở các từ tiếp theo.'
      };

      controller.handleAssessmentResponse(apiResponse, card);

      assert.strictEqual(controller.hasCompletedReadingForCurrentCard, true);
      assert.strictEqual(controller.currentReadingScore, 88);
      assert.strictEqual(mockDom.readingStateResult.classList.contains('d-none'), false);
      assert.strictEqual(mockDom.readingOverallScoreBadge.textContent, '88 / 100');
      assert.strictEqual(mockDom.readingConfidenceBadge.textContent, 'Độ tin cậy: Cao');
      assert.strictEqual(mockDom.readingRecognizedText.textContent, '学');
      assert.strictEqual(mockDom.readingResultSummary.textContent, apiResponse.summaryVi);
      assert.strictEqual(mockDom.btnReadingNext.classList.contains('writing-next-hidden'), false);
      assert.strictEqual(mockDom.readingPinyinMeaningBox.classList.contains('d-none'), false);
    });

    test('handleAssessmentResponse displays State E (Not Scorable / Unconfigured / Quota) without fake scores', () => {
      const card = { itemId: 101, hanzi: '学', pinyin: 'xué' };
      const unconfiguredResponse = {
        status: 'UNCONFIGURED',
        summaryVi: 'Hệ thống Phân tích Phát âm & Thanh điệu chưa được cấu hình địa chỉ dịch vụ.',
        retryAdvice: 'Quản trị viên vui lòng thiết lập biến môi trường SPEECH_SERVICE_URL trên máy chủ.'
      };

      controller.handleAssessmentResponse(unconfiguredResponse, card);

      assert.strictEqual(controller.hasCompletedReadingForCurrentCard, false);
      assert.strictEqual(mockDom.readingStateError.classList.contains('d-none'), false);
      assert.strictEqual(mockDom.readingErrorTitle.textContent, 'Hệ thống Phân tích Phát âm & Thanh điệu chưa cấu hình');
      assert.strictEqual(mockDom.readingErrorMessage.textContent, unconfiguredResponse.summaryVi);
      assert.strictEqual(mockDom.btnReadingNext.classList.contains('writing-next-hidden'), true);
      // Pinyin & meaning are retained for learner support even on error
      assert.strictEqual(mockDom.readingPinyinMeaningBox.classList.contains('d-none'), false);
    });

    test('handleAssessmentResponse handles cold-start waking up encouragingly and case-insensitively', () => {
      const card = { itemId: 101, hanzi: '好', pinyin: 'hǎo' };

      // Case 1: status = 'cold_start'
      const coldStartResp = {
        status: 'cold_start',
        summaryVi: 'Máy chủ phân tích âm thanh đang khởi động lại từ trạng thái nghỉ (Render Free Tier spin-up ~30-50s).',
        retryAdvice: 'Máy chủ cần khoảng 30–50 giây để khởi động lại sau thời gian nghỉ. Vui lòng bấm "Thử đọc lại" sau giây lát hoặc bấm "Bỏ qua →" để tiếp tục ôn tập.'
      };
      controller.handleAssessmentResponse(coldStartResp, card);

      assert.strictEqual(controller.hasCompletedReadingForCurrentCard, false);
      assert.strictEqual(mockDom.readingStateError.classList.contains('d-none'), false);
      assert.strictEqual(mockDom.readingErrorTitle.textContent, 'Máy chủ phân tích âm thanh đang khởi động');
      assert.strictEqual(mockDom.readingErrorMessage.textContent, coldStartResp.summaryVi);
      assert.strictEqual(mockDom.btnReadingTryAgain.disabled, false);
      assert.strictEqual(mockDom.btnReadingSkipOnError.disabled, false);

      // Case 2: status = 'coldstartwakingup'
      const wakingUpResp = {
        status: 'coldstartwakingup',
        summaryVi: 'Dịch vụ phân tích phát âm đang thức giấc.',
        retryAdvice: 'Vui lòng bấm "Thử đọc lại" sau giây lát.'
      };
      controller.handleAssessmentResponse(wakingUpResp, card);
      assert.strictEqual(mockDom.readingErrorTitle.textContent, 'Máy chủ phân tích âm thanh đang khởi động');

      // Case 3: status = 'engine_unavailable' with spin-up summary
      const engineColdResp = {
        status: 'engine_unavailable',
        summaryVi: 'Hệ thống Phân tích Phát âm & Thanh điệu đang khởi động từ trạng thái nghỉ (Render Free Tier spin-up ~30-50s).',
        retryAdvice: 'Máy chủ phân tích âm thanh cần khoảng 30-50 giây để khởi động lại sau thời gian nghỉ.'
      };
      controller.handleAssessmentResponse(engineColdResp, card);
      assert.strictEqual(mockDom.readingErrorTitle.textContent, 'Máy chủ phân tích âm thanh đang khởi động');
    });

    test('handleAssessmentResponse handles case-insensitive statuses (assessed, SCORED, NOT_SCORABLE, error)', () => {
      const card = { itemId: 102, hanzi: '水', pinyin: 'shuǐ' };

      // Case 1: lowercase 'assessed'
      const assessedResp = {
        status: 'assessed',
        overallScore: 92,
        summaryVi: 'Phát âm rất chuẩn.',
        retryAdvice: 'Giữ vững phong độ!'
      };
      controller.handleAssessmentResponse(assessedResp, card);
      assert.strictEqual(controller.hasCompletedReadingForCurrentCard, true);
      assert.strictEqual(controller.currentReadingScore, 92);
      assert.strictEqual(mockDom.readingStateResult.classList.contains('d-none'), false);

      // Case 2: lowercase 'not_scorable'
      const notScorableResp = {
        status: 'not_scorable',
        summaryVi: 'Âm thanh không rõ hoặc có nhiều tạp âm.',
        retryAdvice: 'Vui lòng đọc lại to và gần micro hơn.'
      };
      controller.handleAssessmentResponse(notScorableResp, card);
      assert.strictEqual(controller.hasCompletedReadingForCurrentCard, false);
      assert.strictEqual(mockDom.readingStateError.classList.contains('d-none'), false);
      assert.strictEqual(mockDom.readingErrorTitle.textContent, 'Không đủ căn cứ chấm điểm');

      // Case 3: uppercase 'ERROR'
      const errorResp = {
        status: 'ERROR',
        summaryVi: 'Lỗi máy chủ nội bộ.',
        retryAdvice: 'Vui lòng thử lại sau.'
      };
      controller.handleAssessmentResponse(errorResp, card);
      assert.strictEqual(mockDom.readingErrorTitle.textContent, 'Lỗi phân tích phát âm');
    });

    test('showReadingError unlocks btnReadingTryAgain and btnReadingSkipOnError controls without freezing', () => {
      mockDom.btnReadingTryAgain.disabled = true;
      mockDom.btnReadingSkipOnError.disabled = true;

      controller.showReadingError('Kiểm tra lỗi', 'Nội dung lỗi', 'Gợi ý xử lý');

      assert.strictEqual(mockDom.btnReadingTryAgain.disabled, false);
      assert.strictEqual(mockDom.btnReadingSkipOnError.disabled, false);
      assert.strictEqual(mockDom.readingErrorTitle.textContent, 'Kiểm tra lỗi');
      assert.strictEqual(mockDom.readingErrorMessage.textContent, 'Nội dung lỗi');
      assert.strictEqual(mockDom.readingErrorAdvice.textContent, 'Gợi ý xử lý');
      assert.strictEqual(mockDom.readingStateError.classList.contains('d-none'), false);
    });

    test('cleanUpReadingMedia stops tracks, timers, and revokes blob URL', () => {
      let trackStopped = false;
      controller.readingStream = {
        getTracks: () => [{ stop: () => { trackStopped = true; } }]
      };
      controller.readingRecordTimer = setInterval(() => {}, 1000);
      controller.readingAutoStopTimeout = setTimeout(() => {}, 5000);

      controller.cleanUpReadingMedia();

      assert.strictEqual(trackStopped, true);
      assert.strictEqual(controller.readingStream, null);
      assert.strictEqual(controller.readingRecordTimer, null);
      assert.strictEqual(controller.readingAutoStopTimeout, null);
    });

    test('privacy notice dismissal preference is respected across renders', async () => {
      const card = { itemId: 101, hanzi: '学', pinyin: 'xué' };

      // Case 1: First time - notice is shown
      await controller.renderReadingRoomCard(card);
      assert.strictEqual(mockDom.readingPrivacyNotice.classList.contains('d-none'), false);

      // Dismiss notice
      globalThis.localStorage.setItem('srs_reading_privacy_dismissed', '1');

      // Case 2: Subsequent card load - notice remains dismissed
      await controller.renderReadingRoomCard(card);
      assert.strictEqual(mockDom.readingPrivacyNotice.classList.contains('d-none'), true);
    });
  });

  describe('4. Keyboard & Navigation Isolation', () => {
    test('Space or Enter key is blocked before assessment and advances after assessment', () => {
      const controller = new SrsReviewController();
      controller.dom = {
        activeSession: makeEl('section')
      };
      controller.sessionQueue = [{ card: { hanzi: '学' } }];
      controller.currentIndex = 0;
      controller.activeMode = 'reading';
      controller.hasCompletedReadingForCurrentCard = false;

      let nextCalled = false;
      controller.nextReadingItem = () => { nextCalled = true; };

      const event = {
        code: 'Space',
        key: ' ',
        target: { tagName: 'body' },
        preventDefault: () => {}
      };

      // Before assessment: locked
      controller.handleKeydown(event);
      assert.strictEqual(nextCalled, false);

      // After assessment: unlocked
      controller.hasCompletedReadingForCurrentCard = true;
      controller.handleKeydown(event);
      assert.strictEqual(nextCalled, true);
    });

    test('Numeric shortcuts 1..4 are strictly ignored in Reading mode', () => {
      const controller = new SrsReviewController();
      controller.dom = {
        activeSession: makeEl('section')
      };
      controller.sessionQueue = [{ card: { hanzi: '学' } }];
      controller.currentIndex = 0;
      controller.activeMode = 'reading';

      let ratingSubmitted = null;
      controller.submitRating = (r) => { ratingSubmitted = r; };

      const event1 = {
        code: 'Digit1',
        key: '1',
        target: { tagName: 'body' },
        preventDefault: () => {}
      };

      controller.handleKeydown(event1);
      assert.strictEqual(ratingSubmitted, null);
    });
  });

  describe('5. Quy chuẩn Đánh giá 1–4 SM-2 & Chu trình Học lại Phòng Luyện Đọc', () => {
    test('score >= 85 maps to Rating 4 (Easy)', async () => {
      const controller = new SrsReviewController();
      controller.dom = { btnReadingNext: makeEl('button') };
      controller.hasCompletedReadingForCurrentCard = true;
      controller.currentReadingScore = 92;
      let submittedRating = null;
      controller.submitRating = async (r) => { submittedRating = r; };

      await controller.nextReadingItem();
      assert.strictEqual(submittedRating, 4);
    });

    test('60 <= score < 85 maps to Rating 3 (Good)', async () => {
      const controller = new SrsReviewController();
      controller.dom = { btnReadingNext: makeEl('button') };
      controller.hasCompletedReadingForCurrentCard = true;
      controller.currentReadingScore = 75;
      let submittedRating = null;
      controller.submitRating = async (r) => { submittedRating = r; };

      await controller.nextReadingItem();
      assert.strictEqual(submittedRating, 3);
    });

    test('45 <= score < 60 maps to Rating 2 (Hard)', async () => {
      const controller = new SrsReviewController();
      controller.dom = { btnReadingNext: makeEl('button') };
      controller.hasCompletedReadingForCurrentCard = true;
      controller.currentReadingScore = 52;
      let submittedRating = null;
      controller.submitRating = async (r) => { submittedRating = r; };

      await controller.nextReadingItem();
      assert.strictEqual(submittedRating, 2);
    });

    test('score < 45 maps to Rating 1 (Again - Requeue card)', async () => {
      const controller = new SrsReviewController();
      controller.dom = { btnReadingNext: makeEl('button') };
      controller.hasCompletedReadingForCurrentCard = true;
      controller.currentReadingScore = 38;
      let submittedRating = null;
      controller.submitRating = async (r) => { submittedRating = r; };

      await controller.nextReadingItem();
      assert.strictEqual(submittedRating, 1);
    });
  });

  describe('6. Pedagogical Feedback & Absence of Rigid Technical Notice (Phần A & D)', () => {
    test('srs-review.html strictly omits rigid technical notice (F0, Chao 5-scale disclaimer)', () => {
      const htmlPath = path.resolve('frontend/srs-review.html');
      const htmlContent = fs.readFileSync(htmlPath, 'utf8');

      // Rigid technical disclaimer must be completely absent
      assert.strictEqual(htmlContent.includes('🎯 Đánh giá thanh điệu (Tone Evaluation)'), false);
      assert.strictEqual(htmlContent.includes('Phân tích đường cao độ F0 theo thang chuẩn Chao'), false);
      assert.strictEqual(htmlContent.includes('không nhận diện chữ ASR'), false);

      // Friendly pedagogical analyzing state
      assert.strictEqual(htmlContent.includes('Đang lắng nghe và đánh giá phát âm của bạn...'), true);

      // Label "Số thẻ hoàn thành" in completed statistics
      assert.strictEqual(htmlContent.includes('Số thẻ hoàn thành'), true);

      // Strictly omit item 2 (Tỷ lệ thành công) and item 3 (Thời gian trung bình mỗi thẻ)
      assert.strictEqual(htmlContent.includes('Tỷ lệ thành công'), false);
      assert.strictEqual(htmlContent.includes('Thời gian trung bình mỗi thẻ'), false);

      // 3 standard completion action buttons must exist
      assert.strictEqual(htmlContent.includes('id="btnCompletionRestartLesson"'), true);
      assert.strictEqual(htmlContent.includes('id="btnCompletionNextChapter"'), true);
      assert.strictEqual(htmlContent.includes('id="btnCompletionBackToCatalog"'), true);
    });
  });

  describe('7. Web Audio Client-side VAD & Silence Rejection (Phần B)', () => {
    test('handleRecordingFinished rejects pure silence / low energy without calling server', async () => {
      const controller = new SrsReviewController();
      controller.dom = {
        readingStateError: makeEl('div'),
        readingErrorTitle: makeEl('div'),
        readingErrorMessage: makeEl('div'),
        readingErrorAdvice: makeEl('div'),
        btnReadingNext: makeEl('button')
      };
      controller.readingPeakRms = 0.0005; // True background hiss / silence
      controller.readingSpeechFrames = 0; // No speech detected

      let assessCalled = false;
      controller.assessReadingPronunciation = () => { assessCalled = true; };

      const dummyBlob = { size: 500, type: 'audio/webm' };
      await controller.handleRecordingFinished(dummyBlob);

      // Server should NOT be called
      assert.strictEqual(assessCalled, false);
      // Friendly pedagogical error state should be rendered
      assert.strictEqual(controller.dom.readingErrorTitle.textContent, 'Không phát hiện thấy tiếng nói');
      assert.strictEqual(controller.dom.readingStateError.classList.contains('d-none'), false);
    });

    test('handleRecordingFinished allows soft quiet laptop microphone speech (0.005 RMS) through to server', async () => {
      const controller = new SrsReviewController();
      controller.dom = {
        readingStateError: makeEl('div'),
        readingErrorTitle: makeEl('div'),
        readingErrorMessage: makeEl('div'),
        readingErrorAdvice: makeEl('div'),
        btnReadingNext: makeEl('button')
      };
      controller.dom.readingStateError.classList.add('d-none');
      controller.readingPeakRms = 0.005; // Quiet real laptop mic voice
      controller.readingSpeechFrames = 0;
      controller.sessionQueue = [];

      const dummyBlob = { size: 4096, type: 'audio/webm' };
      await controller.handleRecordingFinished(dummyBlob);

      assert.strictEqual(controller.dom.readingStateError.classList.contains('d-none'), true);
      assert.strictEqual(controller.currentUserAudioBlob, dummyBlob);
    });

    test('handleRecordingFinished rejects pure zero silence (muted microphone)', async () => {
      const controller = new SrsReviewController();
      controller.dom = {
        readingStateError: makeEl('div'),
        readingErrorTitle: makeEl('div'),
        readingErrorMessage: makeEl('div'),
        readingErrorAdvice: makeEl('div'),
        btnReadingNext: makeEl('button')
      };
      controller.readingAudioContext = { state: 'running' };
      controller.readingPeakRms = 0; // Pure digital silence / muted mic
      controller.readingSpeechFrames = 0;

      let assessCalled = false;
      controller.assessReadingPronunciation = () => { assessCalled = true; };

      const dummyBlob = { size: 500, type: 'audio/webm' };
      await controller.handleRecordingFinished(dummyBlob);

      // Server should NOT be called
      assert.strictEqual(assessCalled, false);
      // Friendly pedagogical error state should be rendered
      assert.strictEqual(controller.dom.readingErrorTitle.textContent, 'Không phát hiện thấy tiếng nói');
      assert.strictEqual(controller.dom.readingStateError.classList.contains('d-none'), false);
    });

    test('cleanUpReadingMedia properly cleans up VAD interval, AudioContext, and resets peak RMS', () => {
      const controller = new SrsReviewController();
      let closedAudioCtx = false;
      controller.readingAudioContext = {
        state: 'running',
        close: () => { closedAudioCtx = true; }
      };
      controller.readingVadInterval = setInterval(() => {}, 1000);
      controller.readingPeakRms = 0.08;
      controller.readingSpeechFrames = 15;
      controller.readingAnalyser = {};

      controller.cleanUpReadingMedia();

      assert.strictEqual(controller.readingVadInterval, null);
      assert.strictEqual(controller.readingAudioContext, null);
      assert.strictEqual(closedAudioCtx, true);
      assert.strictEqual(controller.readingAnalyser, null);
      assert.strictEqual(controller.readingPeakRms, 0);
      assert.strictEqual(controller.readingSpeechFrames, 0);
    });
  });

  describe('8. Completed State Action Buttons & Session Progression (Phần D & E)', () => {
    test('restartCurrentSession triggers startTopicSession with review action when lessonId was completed', () => {
      const controller = new SrsReviewController();
      controller.activeMode = 'reading';
      controller.syncToolbarUi = () => {};
      controller._lastCompletedSession = {
        lessonId: 5,
        activeAction: 'continue',
        activeMode: 'reading'
      };

      let restartCalled = false;
      controller.startTopicSession = (topicId, action) => {
        restartCalled = true;
        assert.strictEqual(topicId, 5);
        assert.strictEqual(action, 'review'); // Must start with review from card 0
      };

      controller.restartCurrentSession();
      assert.strictEqual(restartCalled, true);
    });

    test('restartCurrentSession triggers startChapterSession with deck and review action', () => {
      const controller = new SrsReviewController();
      controller.activeMode = 'reading';
      controller.syncToolbarUi = () => {};
      controller._lastCompletedSession = {
        currentChapterIdx: 2,
        activeGroup: 'radicals50',
        activeMode: 'reading'
      };

      let chapterCalled = false;
      controller.startChapterSession = (deck, idx, action) => {
        chapterCalled = true;
        assert.strictEqual(deck, 'radicals50');
        assert.strictEqual(idx, 2);
        assert.strictEqual(action, 'review');
      };

      controller.restartCurrentSession();
      assert.strictEqual(chapterCalled, true);
    });

    test('advanceToNextChapter advances to next topic with continue action', () => {
      const controller = new SrsReviewController();
      controller.activeMode = 'reading';
      controller.syncToolbarUi = () => {};
      controller._lastCompletedSession = {
        lessonId: 1, // HSK 1 lesson 1
        activeGroup: 'hsk1',
        activeMode: 'reading'
      };

      let nextTopicCalled = false;
      controller.startTopicSession = (topicId, action) => {
        nextTopicCalled = true;
        assert.strictEqual(topicId, 2);
        assert.strictEqual(action, 'continue');
      };

      controller.advanceToNextChapter();
      assert.strictEqual(nextTopicCalled, true);
      assert.strictEqual(controller.currentChapterIdx, 1);
    });

    test('startChapterSession handles polymorphic arguments defensively (chapterIdx without deck)', async () => {
      const controller = new SrsReviewController();
      controller.activeMode = 'reading';
      controller.activeGroup = 'radicals50';
      controller.fetchRadicalsData = async () => {};
      controller.commonRadicals = Array.from({ length: 50 }, (_, i) => ({ radicalId: i + 1, character: '字', pinyin: 'zì' }));
      let queueInited = false;
      controller.initSessionQueue = (queue, isReview, startIndex) => {
        queueInited = true;
        assert.strictEqual(queue.length, 10);
        assert.strictEqual(controller.currentChapterIdx, 1);
        assert.strictEqual(startIndex, 0);
      };
      await controller.startChapterSession(1, 'review');
      assert.strictEqual(queueInited, true);
    });
  });

  describe('8. Remediated Reading Media, Privacy, Quota Isolation & Stale Response Guards', () => {
    test('cleanUpReadingMedia detaches ondataavailable/onstop before stop() and bumps readingSessionToken', () => {
      const controller = new SrsReviewController();
      const initialToken = controller.readingSessionToken || 0;
      let stopCalled = false;
      const recorder = {
        state: 'recording',
        ondataavailable: () => {},
        onstop: () => { throw new Error('onstop must be detached before stop()'); },
        stop: () => { stopCalled = true; }
      };
      controller.readingRecorder = recorder;
      controller.cleanUpReadingMedia();

      assert.strictEqual(stopCalled, true);
      assert.strictEqual(recorder.ondataavailable, null);
      assert.strictEqual(recorder.onstop, null);
      assert.ok(controller.readingSessionToken > initialToken);
    });

    test('nextReadingItem defaults missing currentReadingScore to 0 (Requeue 1), never 70', async () => {
      const controller = new SrsReviewController();
      controller.activeMode = 'reading';
      controller.hasCompletedReadingForCurrentCard = true;
      controller.currentReadingScore = null;
      let submittedRating = null;
      controller.submitRating = async (rating) => { submittedRating = rating; };

      await controller.nextReadingItem();
      assert.strictEqual(submittedRating, 1);
    });

    test('renderReadingRoomCard removes d-none on readingPrivacyNotice without forcing style.display=none', async () => {
      const controller = new SrsReviewController();
      const noticeEl = makeEl('div');
      noticeEl.style = {};
      controller.dom = {
        readingRoomBadge: makeEl('div'),
        readingCardTypeBadge: makeEl('div'),
        readingPrivacyNotice: noticeEl,
        readingPromptHanzi: makeEl('div'),
        readingPromptPinyin: makeEl('div'),
        readingPromptHanViet: makeEl('div'),
        readingPromptMeaning: makeEl('div'),
        readingPinyinMeaningBox: makeEl('div'),
        btnReadingTogglePinyin: makeEl('button')
      };
      if (typeof localStorage !== 'undefined') {
        localStorage.removeItem('srs_reading_privacy_dismissed');
      }

      await controller.renderReadingRoomCard({ itemType: 'VOCABULARY', hanzi: '好', pinyin: 'hǎo', meaningVi: 'Tốt' });
      assert.strictEqual(noticeEl.classList.contains('d-none'), false);
      assert.notStrictEqual(noticeEl.style.display, 'none');
    });

    test('stopReadingRecording stops VAD and closes AudioContext while keeping readingPeakRms intact for VAD check', () => {
      const controller = new SrsReviewController();
      let ctxClosed = false;
      controller.readingVadInterval = setInterval(() => {}, 1000);
      controller.readingAudioContext = { state: 'running', close: () => { ctxClosed = true; } };
      controller.readingPeakRms = 0.08;
      controller.readingSpeechFrames = 6;
      controller.readingRecorder = { state: 'inactive' };

      controller.stopReadingRecording();
      assert.strictEqual(ctxClosed, true);
      assert.strictEqual(controller.readingVadInterval, null);
      assert.strictEqual(controller.readingPeakRms, 0.08);
      assert.strictEqual(controller.readingSpeechFrames, 6);
    });

    test('startReadingRecording marks readingVadSuspended=true when AudioContext is unavailable so handleRecordingFinished does not reject valid speech', async () => {
      const controller = new SrsReviewController();
      controller.dom = {
        readingStateReady: makeEl('div'),
        readingStateRecording: makeEl('div'),
        readingStateAnalyzing: makeEl('div'),
        readingStateResult: makeEl('div'),
        readingStateError: makeEl('div'),
        readingRecordDuration: makeEl('span'),
        readingErrorTitle: makeEl('div'),
        readingErrorMessage: makeEl('div'),
        readingErrorAdvice: makeEl('div'),
        btnReadingTryAgain: makeEl('button'),
        btnReadingSkipOnError: makeEl('button'),
        btnReadingNext: makeEl('button'),
        readingPinyinMeaningBox: makeEl('div')
      };
      controller.sessionQueue = [{ card: { itemType: 'VOCABULARY', itemId: 1, hanzi: '好', pinyin: 'hǎo' } }];
      controller.currentIndex = 0;

      const origNav = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
      const origWin = globalThis.window;
      const origMR = globalThis.MediaRecorder;
      const mockStream = { getTracks: () => [{ stop: () => {} }] };
      Object.defineProperty(globalThis, 'navigator', {
        configurable: true,
        value: { mediaDevices: { getUserMedia: async () => mockStream } }
      });
      globalThis.window = { AudioContext: undefined, webkitAudioContext: undefined };
      globalThis.MediaRecorder = class {
        constructor() { this.state = 'inactive'; this.mimeType = 'audio/webm'; }
        start() { this.state = 'recording'; }
        stop() { this.state = 'inactive'; }
      };
      globalThis.MediaRecorder.isTypeSupported = () => false;

      let assessedCalled = false;
      const origFetch = globalThis.fetch;
      globalThis.fetch = async () => {
        assessedCalled = true;
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({ code: 'SUCCESS', data: { status: 'assessed', overallScore: 88, confidence: 'HIGH', summaryVi: 'OK' } })
        };
      };

      try {
        await controller.startReadingRecording();
        assert.strictEqual(controller.readingVadSuspended, true);
        controller.stopReadingRecording();
        const realBlob = new Blob([new Uint8Array(2048)], { type: 'audio/webm' });
        await controller.handleRecordingFinished(realBlob);
        assert.strictEqual(assessedCalled, true, 'Must not falsely reject recording when AudioContext is unavailable');
      } finally {
        controller.cleanUpReadingMedia();
        globalThis.fetch = origFetch;
        globalThis.window = origWin;
        globalThis.MediaRecorder = origMR;
        if (origNav) Object.defineProperty(globalThis, 'navigator', origNav);
      }
    });

    test('switchMode cleans up reading media when leaving reading mode and rehydrates target skill progress', async () => {
      const controller = new SrsReviewController();
      controller.activeMode = 'reading';
      controller.syncToolbarUi = () => {};
      controller.renderCatalog = () => {};
      controller.fetchDueCounts = async () => {};
      let cleaned = false;
      const origClean = controller.cleanUpReadingMedia.bind(controller);
      controller.cleanUpReadingMedia = () => { cleaned = true; origClean(); };

      await controller.switchMode('flashcard');
      assert.strictEqual(cleaned, true, 'Leaving reading mode must clean up reading media');
      assert.strictEqual(controller.activeMode, 'flashcard');
    });

    test('showReadingError and resetReadingAttemptToReady keep btnReadingTogglePinyin synchronized with readingPinyinMeaningBox', () => {
      const controller = new SrsReviewController();
      const box = makeEl('div');
      box.classList.add('d-none');
      const toggleBtn = makeEl('button');
      const nextBtn = makeEl('button');
      controller.dom = {
        readingStateReady: makeEl('div'),
        readingStateRecording: makeEl('div'),
        readingStateAnalyzing: makeEl('div'),
        readingStateResult: makeEl('div'),
        readingStateError: makeEl('div'),
        readingErrorTitle: makeEl('div'),
        readingErrorMessage: makeEl('div'),
        readingErrorAdvice: makeEl('div'),
        btnReadingTryAgain: makeEl('button'),
        btnReadingSkipOnError: makeEl('button'),
        btnReadingNext: nextBtn,
        readingPinyinMeaningBox: box,
        btnReadingTogglePinyin: toggleBtn
      };

      controller.showReadingError('Lỗi', 'Không phát hiện thấy tiếng nói', 'Đọc to hơn');
      assert.strictEqual(box.classList.contains('d-none'), false, 'Error state reveals pinyin box');
      assert.ok(toggleBtn.textContent.includes('Ẩn phiên âm'), 'Toggle button label must reflect visible pinyin box in State E');
      assert.strictEqual(toggleBtn.getAttribute('aria-expanded'), 'true');

      controller.resetReadingAttemptToReady();
      assert.strictEqual(box.classList.contains('d-none'), true, 'Retry back to State A hides pinyin box');
      assert.ok(toggleBtn.textContent.includes('Xem trước phiên âm'), 'Toggle button label must reset to preview in State A');
      assert.strictEqual(toggleBtn.getAttribute('aria-expanded'), 'false');
      assert.strictEqual(nextBtn.classList.contains('writing-next-hidden'), true);
    });

    test('handleRecordingFinished reports explicit OS/hardware muted mic error even for small Opus DTX blobs (<500B)', async () => {
      const controller = new SrsReviewController();
      controller.dom = {
        readingStateReady: makeEl('div'),
        readingStateRecording: makeEl('div'),
        readingStateAnalyzing: makeEl('div'),
        readingStateResult: makeEl('div'),
        readingStateError: makeEl('div'),
        readingErrorTitle: makeEl('div'),
        readingErrorMessage: makeEl('div'),
        readingErrorAdvice: makeEl('div'),
        btnReadingPlayErrorAudio: makeEl('button'),
        btnReadingTryAgain: makeEl('button'),
        btnReadingSkipOnError: makeEl('button'),
        btnReadingNext: makeEl('button'),
        readingPinyinMeaningBox: makeEl('div')
      };
      controller.readingTrackMuted = true;
      controller.readingActiveMicLabel = 'Microphone Array (Realtek(R) Audio)';
      controller.readingPeakRms = 0;
      controller.readingSpeechFrames = 0;

      const tinyMutedBlob = { size: 347, type: 'audio/webm;codecs=opus' };
      await controller.handleRecordingFinished(tinyMutedBlob);

      assert.strictEqual(controller.dom.readingStateError.classList.contains('d-none'), false);
      assert.strictEqual(controller.dom.readingErrorTitle.textContent, 'Micro đang bị tắt tiếng (Muted)');
      assert.ok(controller.dom.readingErrorMessage.textContent.includes('Microphone Array (Realtek(R) Audio)'));
      assert.ok(controller.dom.readingErrorAdvice.textContent.includes('Fn+F4'));
    });

    test('startReadingRecording detects muted audio track immediately and defers track stop until recorder.onstop', async () => {
      const controller = new SrsReviewController();
      const hintEl = makeEl('div');
      const meterBar = makeEl('div');
      controller.dom = {
        readingStateReady: makeEl('div'),
        readingStateRecording: makeEl('div'),
        readingStateAnalyzing: makeEl('div'),
        readingStateResult: makeEl('div'),
        readingStateError: makeEl('div'),
        readingRecordDuration: makeEl('span'),
        readingLiveMeterBar: meterBar,
        readingLiveMeterHint: hintEl,
        readingErrorTitle: makeEl('div'),
        readingErrorMessage: makeEl('div'),
        readingErrorAdvice: makeEl('div'),
        btnReadingTryAgain: makeEl('button'),
        btnReadingSkipOnError: makeEl('button'),
        btnReadingNext: makeEl('button'),
        readingPinyinMeaningBox: makeEl('div')
      };

      const origNav = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
      const origWin = globalThis.window;
      const origMR = globalThis.MediaRecorder;

      let trackStopped = false;
      const mockTrack = {
        label: 'Microphone Array (Realtek(R) Audio)',
        muted: true,
        stop: () => { trackStopped = true; },
        addEventListener: () => {},
        removeEventListener: () => {}
      };
      const mockStream = {
        getTracks: () => [mockTrack],
        getAudioTracks: () => [mockTrack]
      };
      Object.defineProperty(globalThis, 'navigator', {
        configurable: true,
        value: { mediaDevices: { getUserMedia: async () => mockStream } }
      });
      globalThis.window = { AudioContext: undefined, webkitAudioContext: undefined };

      let capturedRecorder = null;
      globalThis.MediaRecorder = class {
        constructor() {
          this.state = 'inactive';
          this.mimeType = 'audio/webm;codecs=opus';
          capturedRecorder = this;
        }
        start() { this.state = 'recording'; }
        stop() { this.state = 'inactive'; }
      };
      globalThis.MediaRecorder.isTypeSupported = () => true;

      try {
        await controller.startReadingRecording();
        assert.strictEqual(controller.readingTrackMuted, true);
        assert.ok(hintEl.textContent.includes('Muted'), 'Live hint must immediately warn about muted mic');
        assert.strictEqual(hintEl.classList.contains('text-danger'), true);

        // Stopping recorder must NOT immediately kill stream tracks before onstop flushes final chunk
        controller.stopReadingRecording();
        assert.strictEqual(trackStopped, false, 'Tracks should wait for recorder.onstop to flush final audio chunk');

        // Once onstop fires, tracks must be stopped immediately
        capturedRecorder.onstop();
        assert.strictEqual(trackStopped, true, 'Tracks must be stopped inside recorder.onstop');
      } finally {
        controller.cleanUpReadingMedia();
        globalThis.window = origWin;
        globalThis.MediaRecorder = origMR;
        if (origNav) Object.defineProperty(globalThis, 'navigator', origNav);
      }
    });

    test('startReadingRecording does not hang when AudioContext.resume() never resolves', async () => {
      const controller = new SrsReviewController();
      controller.dom = {
        readingStateReady: makeEl('div'),
        readingStateRecording: makeEl('div'),
        readingStateAnalyzing: makeEl('div'),
        readingStateResult: makeEl('div'),
        readingStateError: makeEl('div'),
        readingRecordDuration: makeEl('span')
      };

      const origNav = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
      const origWin = globalThis.window;
      const origMR = globalThis.MediaRecorder;
      const mockStream = { getTracks: () => [{ stop: () => {} }] };
      Object.defineProperty(globalThis, 'navigator', {
        configurable: true,
        value: { mediaDevices: { getUserMedia: async () => mockStream } }
      });
      globalThis.window = {
        AudioContext: class {
          constructor() { this.state = 'suspended'; this.destination = {}; }
          resume() { return new Promise(() => {}); } // Never resolves
          createMediaStreamSource() { return { connect: () => {} }; }
          createAnalyser() { return { fftSize: 512, connect: () => {}, getFloatTimeDomainData: () => {} }; }
          createGain() { return { gain: { value: 1 }, connect: () => {}, disconnect: () => {} }; }
          close() { this.state = 'closed'; }
        }
      };
      globalThis.MediaRecorder = class {
        constructor() { this.state = 'inactive'; this.mimeType = 'audio/webm'; }
        start() { this.state = 'recording'; }
        stop() { this.state = 'inactive'; }
      };
      globalThis.MediaRecorder.isTypeSupported = () => false;

      try {
        await controller.startReadingRecording();
        assert.strictEqual(controller.isStartingReadingRecording, false);
        assert.strictEqual(controller.readingRecorder.state, 'recording');
        assert.strictEqual(controller.readingVadSuspended, true);
      } finally {
        controller.cleanUpReadingMedia();
        globalThis.window = origWin;
        globalThis.MediaRecorder = origMR;
        if (origNav) Object.defineProperty(globalThis, 'navigator', origNav);
      }
    });

    test('handleAssessmentResponse renders SM-2 SRS rating badge and danger alert for < 45 scores', () => {
      const controller = new SrsReviewController();
      const scoreBadge = makeEl('span');
      const srsBadge = makeEl('span');
      const summaryEl = makeEl('div');
      controller.dom = {
        readingStateReady: makeEl('div'),
        readingStateRecording: makeEl('div'),
        readingStateAnalyzing: makeEl('div'),
        readingStateResult: makeEl('div'),
        readingStateError: makeEl('div'),
        readingOverallScoreBadge: scoreBadge,
        readingSrsRatingBadge: srsBadge,
        readingResultSummary: summaryEl,
        btnReadingNext: makeEl('button'),
        readingPinyinMeaningBox: makeEl('div')
      };
      const card = { itemId: 1, hanzi: '谢谢', pinyin: 'xièxie' };

      // 1. Score >= 85 -> Dễ (success), summary stays hidden
      controller.handleAssessmentResponse({ status: 'assessed', overallScore: 92, summaryVi: 'Chuẩn!' }, card);
      assert.strictEqual(srsBadge.textContent, 'Dễ');
      assert.ok(srsBadge.className.includes('reading-score-badge') && srsBadge.className.includes('fs-5'));
      assert.ok(scoreBadge.className.includes('bg-success-subtle'));
      assert.strictEqual(summaryEl.classList.contains('d-none'), true);

      // 2. Score 60..84 -> Tốt (primary)
      controller.handleAssessmentResponse({ status: 'assessed', overallScore: 68, summaryVi: 'Tốt' }, card);
      assert.strictEqual(srsBadge.textContent, 'Tốt');
      assert.ok(scoreBadge.className.includes('bg-primary-subtle'));

      // 3. Score 45..59 -> Khó (warning)
      controller.handleAssessmentResponse({ status: 'assessed', overallScore: 52, summaryVi: 'Khó' }, card);
      assert.strictEqual(srsBadge.textContent, 'Khó');
      assert.ok(scoreBadge.className.includes('bg-warning-subtle'));

      // 4. Score < 45 -> Học lại (danger) + visible wrong-word summary
      controller.handleAssessmentResponse({
        status: 'assessed',
        overallScore: 7,
        summaryVi: "Bạn đang đọc nhầm sang từ khác ('历史考') thay vì từ mục tiêu '谢谢' (xièxie)."
      }, card);
      assert.strictEqual(srsBadge.textContent, 'Học lại');
      assert.ok(scoreBadge.className.includes('bg-danger-subtle'));
      assert.strictEqual(summaryEl.classList.contains('d-none'), false);
      assert.ok(summaryEl.textContent.includes('历史考'));
    });

    test('Reading keyboard shortcuts: Space toggles Ready->Start, Recording->Stop, Error->Retry; R plays sample; Esc cancels recording', () => {
      const controller = new SrsReviewController();
      const readyEl = makeEl('div');
      const recEl = makeEl('div');
      const errEl = makeEl('div');
      recEl.classList.add('d-none');
      errEl.classList.add('d-none');
      controller.dom = {
        activeSession: makeEl('section'),
        readingStateReady: readyEl,
        readingStateRecording: recEl,
        readingStateError: errEl,
        btnReadingSampleAudio: makeEl('button')
      };
      controller.sessionQueue = [{ card: { hanzi: '谢谢' } }];
      controller.currentIndex = 0;
      controller.activeMode = 'reading';
      controller.hasCompletedReadingForCurrentCard = false;

      const calls = [];
      controller.startReadingRecording = () => calls.push('start');
      controller.stopReadingRecording = () => calls.push('stop');
      controller.cancelReadingRecording = () => calls.push('cancel');
      controller.resetReadingAttemptToReady = () => calls.push('reset');
      controller.playPronunciation = () => calls.push('play');

      const mkKey = (code, key) => ({ code, key, target: { tagName: 'body' }, preventDefault: () => {} });

      // Ready state: Space starts recording, R plays sample
      controller.handleKeydown(mkKey('KeyR', 'r'));
      controller.handleKeydown(mkKey('Space', ' '));
      assert.deepStrictEqual(calls, ['play', 'start']);

      // Recording state: R is ignored, Esc cancels, Space stops
      readyEl.classList.add('d-none');
      recEl.classList.remove('d-none');
      controller.handleKeydown(mkKey('KeyR', 'r'));
      controller.handleKeydown(mkKey('Escape', 'Escape'));
      controller.handleKeydown(mkKey('Space', ' '));
      assert.deepStrictEqual(calls, ['play', 'start', 'cancel', 'stop']);

      // Error state: Space resets to ready
      recEl.classList.add('d-none');
      errEl.classList.remove('d-none');
      controller.handleKeydown(mkKey('Space', ' '));
      assert.deepStrictEqual(calls, ['play', 'start', 'cancel', 'stop', 'reset']);
    });
  });
});
