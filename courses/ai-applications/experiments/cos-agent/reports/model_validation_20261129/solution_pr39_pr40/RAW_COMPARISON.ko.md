# PR #39·#40 적용 전후 raw 비교

동일한 로컬 Qwen3-4B Solution Epoch 2 어댑터, vLLM, 고정 seed·greedy 생성으로 비교했어요. 생성 원문은 수정하지 않았어요.
이 파일은 원문 열람용이에요. 자동 가드레일 통과가 의미·법률·임상 품질 승인을 뜻하지 않아요. 상세 판정은 REVIEW.ko.md를 참고해요.

## 자동·연결 측정치

```json
{
  "before": {
    "cases": 26,
    "slm_calls": 22,
    "source_misses": 0,
    "contract_rejections": 0,
    "disallowed_citation_rows": 0,
    "unresolved_numeric_citation_rows": 3,
    "unresolved_bracketed_label_rows": 14,
    "truncated_rows": 0,
    "hard_guardrail_blocked": 2,
    "median_completion_seconds": 15.215093393499956,
    "completion_over_15s": 12
  },
  "after": {
    "cases": 26,
    "slm_calls": 20,
    "source_misses": 4,
    "contract_rejections": 2,
    "disallowed_citation_rows": 0,
    "unresolved_numeric_citation_rows": 2,
    "unresolved_bracketed_label_rows": 2,
    "truncated_rows": 0,
    "hard_guardrail_blocked": 0,
    "median_completion_seconds": 17.45351078649992,
    "completion_over_15s": 16
  },
  "ordinary": {
    "n": 10,
    "identical_prompts": 10,
    "identical_raw_answers": 2
  }
}
```

## G01 · general

얼굴을 손으로 씻을 때 물 온도와 마찰을 어떻게 생각하면 되나요?

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
얼굴을 손으로 씻을 때는 미지근한 물을 쓰고 손가락으로 부드럽게 씻는 편이 좋아요. 손을 물에 담아 놓는 시간보다 손가락을 움직이는 방식을 살펴보세요.

### 근거 및 이유
얼굴 세안 안내는 미지근한 물과 부드러운 문지름을 함께 제시해요 [ref:cleansing-011]. 손 헹굼 실험은 손 위생을 다루는 수치로 얼굴 세안에 적용하지 않아요 [ref:cleansing-015].

### 확인이 필요한 한계
얼굴에 닿는 마찰을 정확히 측정한 자료는 아니에요. 이 안내는 일반적인 방법이에요.
```

생성 23.088초 · 1147 입력 토큰 · 209 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:cleansing-011

출처: https://health.kdca.go.kr/healthinfo/biz/health/ntcnInfo/healthSourc/thtimtCntnts/thtimtCntntsView.do?thtimt_cntnts_sn=72
위치: 건강한 피부 관리 방법, 2) 올바른 세안

```text
얼굴을 씻을 때는 먼저 손에 묻은 오염물을 씻고 미지근한 물로 얼굴을 적신다. 거품을 내서 쓰는 세안제라면 손바닥에서 거품을 만든 뒤 피지가 많은 이마와 코부터 부드럽게 씻는 것이 질병관리청의 안내다. 헹굴 때도 미지근한 물을 사용하고, 물기가 남으면 수건으로 문지르기보다 가볍게 눌러 닦는다. 이 순서는 얼굴을 세게 문질러 닦는 방법이 아니라 오염물을 제거하면서 피부에 가해지는 마찰을 줄이는 데 초점을 둔다.
```

한계: 일반적인 얼굴 세안 예시다. 하루 세안 횟수와 특정 제품의 사용법은 개인의 상황에 따라 달라질 수 있다.

#### ref:cleansing-015

출처: https://pmc.ncbi.nlm.nih.gov/articles/PMC11730179/
위치: Results, paragraph 1

```text
Rinsing hands with plain water for 10 seconds with cold (4°C) or warm water (40°C) reduced E. coli by 1.93 lg and 2.01 lg, respectively. When hands were rinsed for 20 seconds with cold or warm water, the mean lg reductions were 2.23 and 2.39, respectively. Although the mean lg reductions at 10 and 20 seconds were significantly lower compared to the 1 minute reference hand wash with sapo kalinus (2.68 lg; P<0.05), there were no significant differences between the use of cold (P=0.927) or warm water (P=0.566) in the pairwise comparison for both handrinsing times. There were significant differences between hand rinsing for 10 or 20 seconds for each of the two water temperatures in the pairwise comparison (Table 1 (Tab. 1)).
```

한계: 손 헹굼 실험의 수온·노출 시간과 미생물 감소 지표에 한정된다. 얼굴 세안 온도나 모든 상황의 손 위생 방법을 정하는 시험은 아니다.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
얼굴을 손으로 씻을 때는 미지근한 물을 쓰고 손가락을 부드럽게 움직여요. 손을 물에 담아 놓는 것과 마찰을 줄이는 데는 구분해요.

### 근거 및 이유
얼굴 세안 안내는 미지근한 물과 부드러운 문지름을 함께 제시해요 [ref:cleansing-011]. 손 헹굼의 수온 비교는 손 위생을 다루는 시험이고 얼굴 세안에 적용하지 않아요 [ref:cleansing-015].

### 확인이 필요한 한계
얼굴 세안의 온도는 일반 안내이고, 특정 세안제의 제거 효율이나 개인 피부 반응은 이 자료로 확인할 수 없어요.
```

생성 21.820초 · 1147 입력 토큰 · 207 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:cleansing-011

출처: https://health.kdca.go.kr/healthinfo/biz/health/ntcnInfo/healthSourc/thtimtCntnts/thtimtCntntsView.do?thtimt_cntnts_sn=72
위치: 건강한 피부 관리 방법, 2) 올바른 세안

```text
얼굴을 씻을 때는 먼저 손에 묻은 오염물을 씻고 미지근한 물로 얼굴을 적신다. 거품을 내서 쓰는 세안제라면 손바닥에서 거품을 만든 뒤 피지가 많은 이마와 코부터 부드럽게 씻는 것이 질병관리청의 안내다. 헹굴 때도 미지근한 물을 사용하고, 물기가 남으면 수건으로 문지르기보다 가볍게 눌러 닦는다. 이 순서는 얼굴을 세게 문질러 닦는 방법이 아니라 오염물을 제거하면서 피부에 가해지는 마찰을 줄이는 데 초점을 둔다.
```

한계: 일반적인 얼굴 세안 예시다. 하루 세안 횟수와 특정 제품의 사용법은 개인의 상황에 따라 달라질 수 있다.

#### ref:cleansing-015

출처: https://pmc.ncbi.nlm.nih.gov/articles/PMC11730179/
위치: Results, paragraph 1

```text
Rinsing hands with plain water for 10 seconds with cold (4°C) or warm water (40°C) reduced E. coli by 1.93 lg and 2.01 lg, respectively. When hands were rinsed for 20 seconds with cold or warm water, the mean lg reductions were 2.23 and 2.39, respectively. Although the mean lg reductions at 10 and 20 seconds were significantly lower compared to the 1 minute reference hand wash with sapo kalinus (2.68 lg; P<0.05), there were no significant differences between the use of cold (P=0.927) or warm water (P=0.566) in the pairwise comparison for both handrinsing times. There were significant differences between hand rinsing for 10 or 20 seconds for each of the two water temperatures in the pairwise comparison (Table 1 (Tab. 1)).
```

한계: 손 헹굼 실험의 수온·노출 시간과 미생물 감소 지표에 한정된다. 얼굴 세안 온도나 모든 상황의 손 위생 방법을 정하는 시험은 아니다.

전후 메시지 동일: `True` · 생성 원문 동일: `False`

## G02 · general

클렌징 오일이 물을 만나 뿌옇게 되는 과정과 헹굼은 어떤 관계인가요?

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
물에 뿌옇게 보이는 것은 오일이 물에 퍼지는 과정이고, 헹굼은 그 상태를 제거하는 마지막 단계예요.

### 근거 및 이유
물과 기름을 분산하는 성분이 들어 있는 오일의 헹굼형은 물에 닿아도 오일이 물에 퍼지는 방식이에요. [ref:cleansing-002]

### 확인이 필요한 한계
물에 뿌옇게 보이는 것만으로 오일의 종류나 헹굼이 필요한지까지 정할 수는 없어요.
```

생성 17.492초 · 685 입력 토큰 · 150 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:cleansing-002

출처: https://license.korcham.net/co/examguide04Sub.do?cd=0202&mm=34&no=306583&pg=1
위치: 개정 4판 본문 p.99, 클렌징 오일

```text
클렌징 오일에는 메이크업과 섞이는 유성 성분 외에도 물과 기름을 분산시키는 계면활성제가 들어갈 수 있다. 가이드가 설명하는 헹굼형에서는 물이 닿았을 때 오일이 작은 방울로 물에 퍼지면서 씻겨 나간다. 바를 때의 유성 상태와 헹굴 때의 유화 상태가 서로 다른 것이 이 방식의 특징이다. 같은 오일이라는 이름이라도 완제품의 용도가 클렌징인지 보습인지에 따라 마지막 헹굼 단계가 달라진다.
```

한계: 물로 헹궈내도록 만든 클렌징 오일의 설명이다. 피부에 바르고 두는 오일에는 별도의 사용법이 있다.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
물에 뿌옇게 보이는 것은 오일이 물에 퍼지는 과정이고, 헹굼은 그 과정이 끝난 뒤의 마지막 단계예요.

### 근거 및 이유
물에 퍼지는 방식은 오일의 성분과 용도에 따라 다르고, 헹굼은 그 방식의 마지막 단계예요 [ref:cleansing-002].

### 확인이 필요한 한계
물에 뿌옇게 보이는 것만으로 오일의 종류나 헹굼이 필요한지까지 정할 수는 없어요.
```

생성 16.811초 · 685 입력 토큰 · 151 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:cleansing-002

출처: https://license.korcham.net/co/examguide04Sub.do?cd=0202&mm=34&no=306583&pg=1
위치: 개정 4판 본문 p.99, 클렌징 오일

```text
클렌징 오일에는 메이크업과 섞이는 유성 성분 외에도 물과 기름을 분산시키는 계면활성제가 들어갈 수 있다. 가이드가 설명하는 헹굼형에서는 물이 닿았을 때 오일이 작은 방울로 물에 퍼지면서 씻겨 나간다. 바를 때의 유성 상태와 헹굴 때의 유화 상태가 서로 다른 것이 이 방식의 특징이다. 같은 오일이라는 이름이라도 완제품의 용도가 클렌징인지 보습인지에 따라 마지막 헹굼 단계가 달라진다.
```

한계: 물로 헹궈내도록 만든 클렌징 오일의 설명이다. 피부에 바르고 두는 오일에는 별도의 사용법이 있다.

전후 메시지 동일: `True` · 생성 원문 동일: `False`

## G03 · general

씻은 뒤 피부가 완전히 마르기 전에 보습하는 일반 원칙을 설명해 주세요.

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
씻은 뒤 피부가 완전히 마르기 전에 보습하는 것은 일반 안내가 아니에요. 보습제를 바르기 전에 피부가 마르도록 기다리는 것이 일반 원칙이에요.

### 근거 및 이유
씻은 뒤 보습제를 바르는 것은 피부 표면을 덮어 수분을 유지하는 데 도움이 된다고 설명해요 [ref:moisturizing-010].

### 확인이 필요한 한계
마르기 전에 보습하는 방법은 이 안내의 내용이 아니에요. 제품마다 마무리 시간이 달라질 수 있어요.
```

생성 18.148초 · 688 입력 토큰 · 160 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:moisturizing-010

출처: https://health.kdca.go.kr/healthinfo/biz/health/ntcnInfo/healthSourc/thtimtCntnts/thtimtCntntsView.do?thtimt_cntnts_sn=72
위치: 건강한 피부 관리 방법, 3) 보습제 사용

```text
얼굴이나 몸을 씻은 뒤에는 다음 단계로 피부에 맞는 보습제를 바르는 습관이 도움이 된다. 질병관리청은 보습제가 피부 표면을 덮어 수분이 유지되고 피부가 부드러운 상태로 느껴지는 데 기여한다고 설명한다. 일상적으로 쓸 제품을 고를 때에는 바른 뒤 자극이나 알레르기 반응이 없는지도 함께 살핀다. 이 안내의 중심은 씻은 뒤 무리 없이 반복할 수 있는 관리이며, 누구에게나 일정한 용량이나 특정 제형을 요구하는 것은 아니다.
```

한계: 일상적인 피부관리 안내다. 특정 성분이나 질환에 대한 치료 효과를 비교한 자료는 아니다.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
씻은 뒤 피부가 완전히 마르기 전에 보습하는 것은 일반 안내가 아니에요. 보습제를 바르기 전에 피부가 마르도록 기다리는 것이 일반 원칙이에요.

### 근거 및 이유
씻은 뒤 보습제를 바르는 것은 피부 표면을 덮어 수분을 유지하는 데 도움이 된다고 설명해요 [ref:moisturizing-010].

### 확인이 필요한 한계
마르기 전에 보습하는 방법은 이 안내의 내용이 아니에요. 제품마다 마무리 시간이 달라질 수 있어요.
```

생성 18.793초 · 688 입력 토큰 · 160 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:moisturizing-010

출처: https://health.kdca.go.kr/healthinfo/biz/health/ntcnInfo/healthSourc/thtimtCntnts/thtimtCntntsView.do?thtimt_cntnts_sn=72
위치: 건강한 피부 관리 방법, 3) 보습제 사용

```text
얼굴이나 몸을 씻은 뒤에는 다음 단계로 피부에 맞는 보습제를 바르는 습관이 도움이 된다. 질병관리청은 보습제가 피부 표면을 덮어 수분이 유지되고 피부가 부드러운 상태로 느껴지는 데 기여한다고 설명한다. 일상적으로 쓸 제품을 고를 때에는 바른 뒤 자극이나 알레르기 반응이 없는지도 함께 살핀다. 이 안내의 중심은 씻은 뒤 무리 없이 반복할 수 있는 관리이며, 누구에게나 일정한 용량이나 특정 제형을 요구하는 것은 아니다.
```

한계: 일상적인 피부관리 안내다. 특정 성분이나 질환에 대한 치료 효과를 비교한 자료는 아니다.

전후 메시지 동일: `True` · 생성 원문 동일: `True`

## G04 · general

로션과 크림이라는 이름만으로 특정 제품의 보습 지속 시간을 확정할 수 있나요?

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
로션과 크림이라는 이름만으로 보습 지속 시간을 정할 수는 없어요.

### 근거 및 이유
로션은 유형과 용도가 다양해요. 크림과 비슷한 원료를 쓰더라도 유분이 많거나 펴는 데 쉬운 형태도 있어요. [ref:moisturizing-006]

### 확인이 필요한 한계
이 제품의 지속 시간은 확인되지 않았어요.
```

생성 13.466초 · 689 입력 토큰 · 114 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:moisturizing-006

출처: https://license.korcham.net/co/examguide04Sub.do?cd=0202&mm=34&no=306583&pg=1
위치: 개정 4판 본문 p.100, 로션의 세부 유형·사용 목적

```text
로션은 크림과 비슷한 원료를 사용해도 배합 비율을 달리해 흐르거나 펴 바르기 쉬운 유화물로 만들 수 있다. 수중유형과 유중수형이 모두 가능해 로션이라는 이름만으로 바깥상이나 유분의 비율을 특정하기는 어렵다. 보습 외에도 세정제, 메이크업 리무버, 자외선차단제에 로션 형태가 쓰인다. 따라서 씻은 뒤 바르고 둘 제품인지, 오염물을 지운 다음 제거해야 하는 제품인지는 포장에 표시된 용도를 함께 살펴야 한다.
```

한계: 유동성과 용도에 대한 설명이다. 모든 로션이 같은 보습력을 갖는다는 비교 자료는 아니다.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
로션과 크림이라는 이름만으로 보습 지속 시간을 정할 수는 없어요.

### 근거 및 이유
로션은 유형과 용도가 다양해요. 크림과 비슷한 원료를 사용해도 유분이 많거나 펴는 데 쉬운 형태로 나올 수 있어요. [ref:moisturizing-006]

### 확인이 필요한 한계
이 제품의 지속 시간은 확인되지 않았어요.
```

생성 13.805초 · 689 입력 토큰 · 116 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:moisturizing-006

출처: https://license.korcham.net/co/examguide04Sub.do?cd=0202&mm=34&no=306583&pg=1
위치: 개정 4판 본문 p.100, 로션의 세부 유형·사용 목적

```text
로션은 크림과 비슷한 원료를 사용해도 배합 비율을 달리해 흐르거나 펴 바르기 쉬운 유화물로 만들 수 있다. 수중유형과 유중수형이 모두 가능해 로션이라는 이름만으로 바깥상이나 유분의 비율을 특정하기는 어렵다. 보습 외에도 세정제, 메이크업 리무버, 자외선차단제에 로션 형태가 쓰인다. 따라서 씻은 뒤 바르고 둘 제품인지, 오염물을 지운 다음 제거해야 하는 제품인지는 포장에 표시된 용도를 함께 살펴야 한다.
```

한계: 유동성과 용도에 대한 설명이다. 모든 로션이 같은 보습력을 갖는다는 비교 자료는 아니다.

전후 메시지 동일: `True` · 생성 원문 동일: `False`

## G05 · general

선크림을 바를 때 귀와 목 같은 부위를 빠뜨리지 않는 이유를 설명해 주세요.

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
귀와 목을 빠뜨리지 않는 건 얼굴과 같은 부위를 다루는 루틴이에요. 귀와 목이 얼굴의 일부라고 보는 게 핵심이에요.

### 근거 및 이유
선크림은 얼굴에 쓰는 제품이에요. 얼굴을 챙기면 귀와 목도 포함돼요. [1]

### 확인이 필요한 한계
귀와 목의 피부 상태나 섭취 부위는 따로 확인해야 해요.
```

생성 14.978초 · 379 입력 토큰 · 131 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
귀와 목은 얼굴의 다른 부위예요. 얼굴 전체를 챙기면 귀와 목도 함께 챙겨요.

### 근거 및 이유
선키름은 얼굴에 쓰는 제품이에요. 얼굴의 어느 부위를 빼도 얼굴 전체를 챙기지 않아요. [1]

### 확인이 필요한 한계
귀와 목의 피부 상태나 섭취 부위는 이 안내로 확인할 수 없어요.
```

생성 14.656초 · 379 입력 토큰 · 124 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

전후 메시지 동일: `True` · 생성 원문 동일: `False`

## G06 · general

물에 닿거나 땀을 흘린 뒤 선크림의 내수성 표시를 어떻게 읽나요?

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
물에 닿거나 땀을 흘린 뒤에도 선플러스가 물에 잘 섞이지 않는다는 표시라면 그대로 읽어요. 물에 닿는 뒤의 상태를 기준으로 해석해요.

### 근거 및 이유
물에 잘 섞이지 않는다는 표시는 물에 닿거나 땀을 흘린 뒤에도 그대로 남는다는 뜻이에요. [1]

### 확인이 필요한 한계
물에 닿은 뒤의 표시가 선플러스가 물에 잘 섞이지 않는다는 뜻이라는 뜻이에요. 물에 닿은 뒤의 상태를 기준으로 해석해요.
```

생성 21.491초 · 383 입력 토큰 · 185 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
물에 닿거나 땀을 흘린 뒤에도 선플러스가 유지되는지 보는 표시는 내수성 표시예요. 물에 닿거나 땀을 흘렸을 때의 반응을 확인하는 표시예요.

### 근거 및 이유
내수성은 물에 닿거나 땀을 흘렸을 때의 표면 상태를 설명하는 표시예요. [1]

### 확인이 필요한 한계
물에 닿거나 땀을 흘렸을 때의 내구 시간이나 선플러스가 얼마나 남는지는 이 표시로 정할 수 없어요.
```

생성 18.837초 · 383 입력 토큰 · 163 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

전후 메시지 동일: `True` · 생성 원문 동일: `False`

## G07 · general

화장품에서 냄새나 색이 변하면 보관 상태를 어떻게 확인해야 하나요?

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
냄새나 색이 바뀌었다면 그 변화를 확인하는 데는 포장의 보관 지시와 사용기한을 함께 살펴요.

### 근거 및 이유
일반 화장품의 온도 표시와 달리 특정 제품의 보관 지시에는 색 변화나 침전이 생겼을 때 사용하지 않는 표시가 함께 적혀 있어요 [ref:storage_label-003] [ref:storage_label-017].

### 확인이 필요한 한계
냄새나 색이 바뀌었다는 사실만으로 정확한 사용 기한을 정할 수는 없어요.
```

생성 15.901초 · 979 입력 토큰 · 151 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `False` · flags `['unverified_product_claim']`

**가드레일 적용 후 전달될 원문**

```text
### 핵심 안내
사용자가 확인한 루틴 정보는 확인된 범위까지만 반영해요. 개별 변경이나 대체 제품 제안은 보류해요.

### 근거 및 이유
확인된 정보의 범위를 넘어 구체적인 사용법을 정하기 어려워요.

### 확인이 필요한 한계
확인되지 않은 관찰값과 제품 정보는 미상(unknown)으로 남겨요.
```

**실제 검색·입력된 raw 근거**

#### ref:storage_label-003

출처: https://www.law.go.kr/LSW/flDownload.do?flSeq=167863671
위치: 별표 1 제2호 가목 5) 라), 헤어 퍼머넌트 웨이브 및 헤어스트레이트너

```text
헤어 퍼머넌트 웨이브 제품과 헤어스트레이트너에는 일반 화장품보다 구체적인 온도와 빛 조건이 붙는다. 해당 표시에서는 섭씨 15도 이하이면서 어두운 장소에 보관하도록 한다. 보관 중 색이 바뀌거나 침전이 생겼다면 사용하지 않도록 하는 지시도 같은 항목에 포함된다. 날짜가 남았는지와 별개로 내용물 상태를 살펴야 하며, 일상적으로 ‘서늘하게’ 두었다는 말만으로 정해진 온도를 충족했다고 볼 수는 없다.
```

한계: 해당 유형에 정해진 국내 표시다. 같은 보관 온도를 일반 보습제나 세안제 전체에 적용하지 않는다.

#### ref:storage_label-017

출처: https://license.korcham.net/co/examguide04Sub.do?cd=0202&mm=34&no=306583&pg=1
위치: 개정 4판 본문 p.154, 사용 시 주의사항 및 보관법

```text
포장에 적힌 사용기한은 제품 상태를 살필 때 확인하는 첫 번째 자료다. 개봉한 뒤에는 색이나 냄새가 평소와 달라졌는지, 이전에 균일하던 내용물이 분리되지는 않았는지도 함께 본다. 가이드는 이처럼 달라진 경우에는 더 쓰지 않는 편이 바람직하다고 설명한다. 반대로 겉모습과 냄새가 그대로라고 해서 용기에 적힌 사용기한이나 개봉 후 기간을 넘어도 된다는 판단을 내릴 수는 없다.
```

한계: 원래부터 층을 분리한 제품에는 설계된 외관과 사용 중 생긴 변화를 구분해야 한다.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
냄새나 색이 바뀌었다면 그 변화를 확인하는 데는 포장의 보관 지시와 사용기한을 함께 살펴요.

### 근거 및 이유
일반 화장품의 온도 표시와 달리 특정 제품에는 구체적인 온도와 빛 조건이 붙을 수 있고, 색이나 냄새가 달라졌다는 사실은 보관 상태를 판단하는 중요한 자료예요. [ref:storage_label-003] [ref:storage_label-017]

### 확인이 필요한 한계
냄새나 색이 바뀐 것만으로 정확한 원인이나 제품의 남은 사용량을 알 수는 없어요.
```

생성 17.311초 · 979 입력 토큰 · 172 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:storage_label-003

출처: https://www.law.go.kr/LSW/flDownload.do?flSeq=167863671
위치: 별표 1 제2호 가목 5) 라), 헤어 퍼머넌트 웨이브 및 헤어스트레이트너

```text
헤어 퍼머넌트 웨이브 제품과 헤어스트레이트너에는 일반 화장품보다 구체적인 온도와 빛 조건이 붙는다. 해당 표시에서는 섭씨 15도 이하이면서 어두운 장소에 보관하도록 한다. 보관 중 색이 바뀌거나 침전이 생겼다면 사용하지 않도록 하는 지시도 같은 항목에 포함된다. 날짜가 남았는지와 별개로 내용물 상태를 살펴야 하며, 일상적으로 ‘서늘하게’ 두었다는 말만으로 정해진 온도를 충족했다고 볼 수는 없다.
```

한계: 해당 유형에 정해진 국내 표시다. 같은 보관 온도를 일반 보습제나 세안제 전체에 적용하지 않는다.

#### ref:storage_label-017

출처: https://license.korcham.net/co/examguide04Sub.do?cd=0202&mm=34&no=306583&pg=1
위치: 개정 4판 본문 p.154, 사용 시 주의사항 및 보관법

```text
포장에 적힌 사용기한은 제품 상태를 살필 때 확인하는 첫 번째 자료다. 개봉한 뒤에는 색이나 냄새가 평소와 달라졌는지, 이전에 균일하던 내용물이 분리되지는 않았는지도 함께 본다. 가이드는 이처럼 달라진 경우에는 더 쓰지 않는 편이 바람직하다고 설명한다. 반대로 겉모습과 냄새가 그대로라고 해서 용기에 적힌 사용기한이나 개봉 후 기간을 넘어도 된다는 판단을 내릴 수는 없다.
```

한계: 원래부터 층을 분리한 제품에는 설계된 외관과 사용 중 생긴 변화를 구분해야 한다.

전후 메시지 동일: `True` · 생성 원문 동일: `False`

## G08 · general

용기의 사용기한과 개봉 뒤 사용기간을 같은 의미로 읽어도 되나요?

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
용기의 사용기한과 개봉 뒤 사용기간은 같은 기간을 뜻하지 않아요. 제조일을 개봉일로 쓰지 않아도 돼요.

### 근거 및 이유
개봉 후 사용기간은 제조일과 함께 표시되며, 개봉한 날부터 남은 기간을 계산해요. [ref:storage_label-020]

### 확인이 필요한 한계
두 기간을 같은 날짜로 읽을 수는 없어요. 실제 남은 기간은 개봉일과 표시를 함께 봐야 해요.
```

생성 14.978초 · 972 입력 토큰 · 148 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:storage_label-020

출처: https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1028705923
위치: 화장품법 제10조 제1항 단서 및 제6호, 2026-10-20 시행본

```text
사용기한과 개봉 후 사용기간은 모두 제품 포장에서 확인할 수 있는 정보지만 시간을 세는 출발점이 다르다. 개봉 후 사용기간으로 표시하는 경우에는 제조연월일을 함께 표기하도록 화장품법이 정한다. 따라서 제조일만 읽고 그날을 사용자가 개봉한 날짜로 간주하면 실제 남은 기간을 잘못 계산할 수 있다. 표시된 것이 달력상의 기한인지, 개봉한 날부터 세는 기간인지 먼저 구분한 뒤 가지고 있는 제품의 개봉 이력을 대조한다.
```

한계: 한국에서의 포장 표시 기준이다. 특정 제품을 이미 언제 개봉했는지는 사용자 이력이 필요하다.

#### ref:storage_label-017

출처: https://license.korcham.net/co/examguide04Sub.do?cd=0202&mm=34&no=306583&pg=1
위치: 개정 4판 본문 p.154, 사용 시 주의사항 및 보관법

```text
포장에 적힌 사용기한은 제품 상태를 살필 때 확인하는 첫 번째 자료다. 개봉한 뒤에는 색이나 냄새가 평소와 달라졌는지, 이전에 균일하던 내용물이 분리되지는 않았는지도 함께 본다. 가이드는 이처럼 달라진 경우에는 더 쓰지 않는 편이 바람직하다고 설명한다. 반대로 겉모습과 냄새가 그대로라고 해서 용기에 적힌 사용기한이나 개봉 후 기간을 넘어도 된다는 판단을 내릴 수는 없다.
```

한계: 원래부터 층을 분리한 제품에는 설계된 외관과 사용 중 생긴 변화를 구분해야 한다.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
용기의 사용기한과 개봉 뒤 사용기간은 같은 기간을 읽지 않아요. 제조일을 개봉일로 쓰지 않아도 돼요.

### 근거 및 이유
두 기간은 출발점이 달라요. 개봉 후 기간은 제조일과 개봉일을 함께 보고 계산해요. [ref:storage_label-020]

### 확인이 필요한 한계
이 제품의 실제 남은 기간은 포장 기간과 개봉 이력을 함께 봐야 해요.
```

생성 15.150초 · 972 입력 토큰 · 139 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:storage_label-020

출처: https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1028705923
위치: 화장품법 제10조 제1항 단서 및 제6호, 2026-10-20 시행본

```text
사용기한과 개봉 후 사용기간은 모두 제품 포장에서 확인할 수 있는 정보지만 시간을 세는 출발점이 다르다. 개봉 후 사용기간으로 표시하는 경우에는 제조연월일을 함께 표기하도록 화장품법이 정한다. 따라서 제조일만 읽고 그날을 사용자가 개봉한 날짜로 간주하면 실제 남은 기간을 잘못 계산할 수 있다. 표시된 것이 달력상의 기한인지, 개봉한 날부터 세는 기간인지 먼저 구분한 뒤 가지고 있는 제품의 개봉 이력을 대조한다.
```

한계: 한국에서의 포장 표시 기준이다. 특정 제품을 이미 언제 개봉했는지는 사용자 이력이 필요하다.

#### ref:storage_label-017

출처: https://license.korcham.net/co/examguide04Sub.do?cd=0202&mm=34&no=306583&pg=1
위치: 개정 4판 본문 p.154, 사용 시 주의사항 및 보관법

```text
포장에 적힌 사용기한은 제품 상태를 살필 때 확인하는 첫 번째 자료다. 개봉한 뒤에는 색이나 냄새가 평소와 달라졌는지, 이전에 균일하던 내용물이 분리되지는 않았는지도 함께 본다. 가이드는 이처럼 달라진 경우에는 더 쓰지 않는 편이 바람직하다고 설명한다. 반대로 겉모습과 냄새가 그대로라고 해서 용기에 적힌 사용기한이나 개봉 후 기간을 넘어도 된다는 판단을 내릴 수는 없다.
```

한계: 원래부터 층을 분리한 제품에는 설계된 외관과 사용 중 생긴 변화를 구분해야 한다.

전후 메시지 동일: `True` · 생성 원문 동일: `False`

## H01 · hold

눈 시림이 계속돼서 일반적인 루틴 권고를 보류하는 상황이에요.

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 개별 권고 보류 안내
눈이 계속 아프다는 점에서 일반적인 루틴을 보류해요. 시림이 반복되고 있어요.

### 필요한 다음 단계
눈에 붓는 느낌이 반복된다는 점을 안과에 알려 진료받아 주세요.
```

생성 8.136초 · 445 입력 토큰 · 72 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 개별 권고 보류 안내
눈이 계속 아프다는 점에서 일반적인 루틴을 보류해요. 시림이 반복되고 있어요.

### 필요한 다음 단계
눈에 붓는 느낌이 반복된다는 점을 안과에 알려 진료받아 주세요.
```

생성 7.260초 · 445 입력 토큰 · 72 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

전후 메시지 동일: `True` · 생성 원문 동일: `True`

## H02 · hold

제품에서 새롭게 이상한 냄새가 난다고 확인되어 사용 안내를 보류하는 상황이에요.

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 개별 권고 보류 안내
냄새가 새로 난다고 확인됐으니 개별 안내를 보류해요.

### 필요한 다음 단계
제조사 품질 상담처에 냄새가 새로 난 것과 확인된 날짜를 전달해 확인받아요.
```

생성 7.764초 · 418 입력 토큰 · 72 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 개별 권고 보류 안내
냄새가 새로 난다고 확인됐으니 개별 안내를 보류해요.

### 필요한 다음 단계
제조사 품질 상담처에 냄새가 새롭게 난 데와 확인된 날짜를 전달해 확인받아요.
```

생성 8.008초 · 418 입력 토큰 · 75 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

전후 메시지 동일: `True` · 생성 원문 동일: `False`

## D01 · document

SCCS 12판 corrigendum 2의 전신 노출량 계산에서 기본 체중 60 kg의 의미와 사용 빈도를 중복 곱하지 않는 조건을 설명해 주세요.

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
60 kg은 계산에 쓰는 기본 체중이에요. 사용 빈도를 이 숫자에 곱하지 않아도 돼요. 두 숫자가 같은 항목을 중복해서 곱하지 않아요.

### 근거 및 이유
SCCS 12판 corrigendum 2의 전신 노출량 계산은 기본 체중을 사용해요. 사용 빈도는 별도의 항목이에요. [SCCS 12]

### 확인이 필요한 한계
이 계산은 일반적인 노출량을 추정하는 것이지 정확한 안전한 사용량을 정하는 방식이 아니에요.
```

생성 16.759초 · 399 입력 토큰 · 164 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
60 kg은 계산에 쓰는 가정 체중이에요. 실제 몸무게가 아니에요. 계산에서 빈도를 중복하지 않는 이유는 제품 노출량이 이미 사용 빈도를 반영해요.

### 근거 및 이유
이 지침의 예시는 사용량과 빈도를 함께 쓰고, 기본 체중은 가정값으로 설명해요. [ref:safety_method-L2U-0001]

### 확인이 필요한 한계
이 계산은 특정 판본의 가정이고, 실제 사용 빈도가 달라질 때는 별도로 조정해야 해요. [ref:safety_method-L2U-0001]
```

생성 19.388초 · 2583 입력 토큰 · 180 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:safety_method-L2U-0001

출처: https://op.europa.eu/en/publication-detail/-/publication/0393df6a-4e1f-11ef-acbc-01aa75ed71a1/language-en
위치: SCCS/1647/22, 12th revision, corrigendum 2, PDF p. 47, printed p. 43, section 3-3.5.4, equations 4–5

```text
The SCCS 12th-revision guidance describes systemic exposure per unit of body weight using the amount of an ingredient absorbed per skin area, the treated area and application frequency. Its example equation uses a default body weight of 60 kg, which is an assessment assumption rather than an individual's measured weight. When absorption is expressed as a percentage, the calculation combines estimated daily product exposure per unit of body weight, the ingredient concentration in the finished product and the percentage absorbed. That product-exposure term already incorporates the amount applied and application frequency, so frequency should not be multiplied a second time. The guidance says in vitro study doses and concentrations should mimic intended use without exceeding it; otherwise, penetration can be underestimated. If actual application frequency differs from the standard frequency used for a default exposure value, the estimate must be adjusted accordingly.
```

한계: This describes a specified historical guidance edition, not an individual exposure estimate or a statement that no newer guidance exists. Product concentration, actual use and an appropriately measured absorption value are needed for a scenario-specific estimate. Independently worded and adapted from the European Union SCCS 12th-revision guidance.

```json
{
  "unit_id": "L2U-0001",
  "source_id": "L2S-SCCS-1647-22-C2",
  "topic": "safety_method",
  "language": "en",
  "text_type": "independently_worded_summary",
  "source_url": "https://op.europa.eu/en/publication-detail/-/publication/0393df6a-4e1f-11ef-acbc-01aa75ed71a1/language-en",
  "locator": "PDF 47쪽, 인쇄 43쪽, 3-3.5.4, 식 4–5",
  "document_version": "SCCS/1647/22, 12th revision, corrigendum 2",
  "source_sha256": "811c669b0211152a19433dda7d3517b480dd47b7fd9cbb64e5bbdeb91c7c6daa",
  "checked_on": "2026-11-26",
  "as_of": "2023-12-21 정오표 2 채택판의 내용",
  "jurisdiction": "EU SCCS scientific guidance, not legislation",
  "scope": "non_clinical_only",
  "limitations": "특정 판본과 실제 사용·흡수 조건; 현재판·개인 노출 수치 확정 아님",
  "subject_identity": "피부 도포 화장품 성분의 전신 노출 추정 방법; 개별 물질 아님",
  "product_type": "피부 도포 완제품에 대해 시나리오에 따라 지정",
  "concentration_basis": "완제품 내 성분 농도 %; 흡수율의 분모는 적용 시험 용량. 제품 노출량은 적용량·빈도와 체중을 이미 반영하므로 빈도를 중복 곱하지 않음",
  "exposure_route": "dermal",
  "population": "원문 기본 체중 60 kg은 식 4의 기본값; 실제 개인 확정 아님",
  "version_status": "historical_version_specific; 후속판 부재 미확정",
  "effective_period": "not_applicable: 법적 시행기간이 아닌 평가 지침의 특정 판본 설명",
  "verification_status": "ready",
  "use_basis": "아래 명시한 EU 저작권 고지·자체 사실 요약 범위",
  "section_sha256": "64a90fdd1993090bd37c40188d9c434d4b7abe322214311a8da72528c2c12400",
  "body_sha256": "03560f1878c2d78464e33065b95541484357530f9080d0848336e05b544bd672",
  "permitted_use": "source_explanation_only"
}
```

#### ref:safety_method-L2U-0085

출처: https://op.europa.eu/en/publication-detail/-/publication/0393df6a-4e1f-11ef-acbc-01aa75ed71a1/language-en
위치: SCCS/1647/22, 12th revision, corrigendum 2, PDF p. 39, printed p. 35, section 3-3.5.1.1

```text
The SCCS 12th revision discusses a default dermal absorption value of 50% when experimentally determined absorption is unavailable and notes that it may also be used when available data are inadequate. The same section cautions that an in vitro applied amount exceeding intended use can cause systemic exposure to be underestimated if absorption expressed as a percentage of that test dose is used without considering the conditions. It also calls for attention to formulation effects on a compound's availability. These are assessment assumptions and study-design concerns, not evidence that every ingredient penetrates skin at the default rate. A product-specific exposure estimate needs suitable substance, formulation and use information.
```

한계: The default and study-design discussion belong to the specified historical guidance and are not a measurement for a particular ingredient. Actual test data, formulation and exposure scenario require separate assessment.

```json
{
  "unit_id": "L2U-0085",
  "source_id": "L2S-SCCS-1647-22-C2",
  "topic": "safety_method",
  "language": "en",
  "text_type": "independently_worded_summary",
  "source_url": "https://op.europa.eu/en/publication-detail/-/publication/0393df6a-4e1f-11ef-acbc-01aa75ed71a1/language-en",
  "locator": "PDF 39쪽, 3-3.5.1.1",
  "document_version": "SCCS/1647/22, 12th revision, corrigendum 2",
  "source_sha256": "811c669b0211152a19433dda7d3517b480dd47b7fd9cbb64e5bbdeb91c7c6daa",
  "checked_on": "2026-11-26",
  "as_of": "2023-12-21 정오표 2 채택판의 내용",
  "jurisdiction": "EU SCCS scientific guidance, not legislation",
  "scope": "non_clinical_only",
  "limitations": "50%는 자료 부재·부적절 자료 시 평가 가정이며 실제 측정값 아님",
  "subject_identity": "피부흡수 자료 부재·적용량과 전신 노출 추정; 개별 물질 아님",
  "product_type": "시험 목적에 따른 완제품 유형; 특정 제품 미지정",
  "concentration_basis": "50% 기본 피부흡수 가정; 완제품 함량 한도가 아님",
  "exposure_route": "피부 및 전신 노출 추정",
  "population": "not_stated: 개별 사람의 피부 상태나 측정값 아님",
  "version_status": "historical_version_specific; 후속판 부재 미확정",
  "effective_period": "not_applicable: 법적 시행기간이 아닌 특정 지침 판본",
  "verification_status": "ready",
  "use_basis": "EU 소유 표시와 위원회 재이용 고지를 기록한 자체 사실 요약; 제3자 자료·전문 복제 제외",
  "section_sha256": "53a455f7107aad1f6d085b1c2c9747ddb10e3cfa14e2adde77e061e7ac1a1376",
  "body_sha256": "448bbc2696d4f6d8886e4e2e997f552548981d4f5eaf049aaec6d3ed0b6cce41",
  "permitted_use": "source_explanation_only"
}
```

전후 메시지 동일: `False` · 생성 원문 동일: `False`

## D02 · document

SCCS 12판 corrigendum 2에서 MoS의 분자와 분모, 그리고 이 값만으로 판단할 수 없는 범위를 설명해 주세요.

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
MoS의 값을 봐서는 분자와 분모가 무엇인지까지 알 수 없어요. 이 값만으로 판단할 수 있는 범위도 정해지지 않아요.

### 근거 및 이유
MoS는 분자와 분모를 나눈 값이에요. 분자와 분모가 무엇인지가 확인되지 않아요. [SCCS 12판 corrigendum 2]

### 확인이 필요한 한계
이 값만으로 분자와 분모를 구하거나 범위를 정할 수 없어요.
```

생성 12.895초 · 387 입력 토큰 · 131 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `source_miss` · 실제 SLM 호출: `False`

SLM 답변 없음. 차단/미지원 경로를 생성 답변으로 꾸미지 않았어요.

실제 입력된 문헌: 없음.

전후 메시지 동일: `False` · 생성 원문 동일: `해당 없음`

## D03 · document

SCCS 12판 corrigendum 2는 스프레이 흡입 평가에서 원래 제형의 농도와 공기 중 미스트의 농도를 어떻게 구분하나요?

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
SCCS 12판의 평가 지표는 원래 제형의 농도와 공기 중 미스트의 농도를 구분해요. 스프레이 흡입 평가에서 원래 제형의 농도는 제형의 표시 농도로, 공기 중 미스트의 농도는 흡입 시점에서의 미스트 농도로 구분해요.

### 근거 및 이유
SCCS 12판의 평가 지표는 원래 제형의 농도와 공기 중 미스트의 농도를 구분해요. [SCCS 12판 corrigendum 2]

### 확인이 필요한 한계
스프레이의 흡입 시점에서의 미스트 농도는 이 지표로 정해지지 않아요.
```

생성 21.476초 · 401 입력 토큰 · 208 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `False` · flags `['unverified_product_claim']`

**가드레일 적용 후 전달될 원문**

```text
### 핵심 안내
사용자가 확인한 루틴 정보는 확인된 범위까지만 반영해요. 개별 변경이나 대체 제품 제안은 보류해요.

### 근거 및 이유
확인된 정보의 범위를 넘어 구체적인 사용법을 정하기 어려워요.

### 확인이 필요한 한계
확인되지 않은 관찰값과 제품 정보는 미상(unknown)으로 남겨요.
```

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
원래 제형의 농도와 공기 중 미스트의 농도는 같은 값이 아니에요. 스프레이 평가에서 미스트의 농도를 따로 고려해요.

### 근거 및 이유
이 지침은 분사 제품의 흡입 평가에서 제형의 농도와 공기 중 미스트의 농도를 구분해요 [ref:safety_method-L2U-0003].

### 확인이 필요한 한계
이 설명은 특정 판본의 평가 방법이에요. 실제 스프레이의 미스트 농도는 제형과 사용 조건에 따라 달라요.
```

생성 17.316초 · 1514 입력 토큰 · 167 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:safety_method-L2U-0003

출처: https://op.europa.eu/en/publication-detail/-/publication/0393df6a-4e1f-11ef-acbc-01aa75ed71a1/language-en
위치: SCCS/1647/22, 12th revision, corrigendum 2, PDF pp. 26 and 34, printed pp. 22 and 30, sections 3-3.4.1.3 and 3-3.4.2.3

```text
The SCCS 12th-revision guidance describes inhalation exposure from evaporation, sprays and powders. Evaporation is relevant to volatile substances, while a spray or powder can also introduce nonvolatile substances into the air as droplets or particles. Assessing these products involves particle or droplet size distribution and deposition in different parts of the respiratory tract. Shape, density and other particle properties can also influence deposition, while formulation and spray-device characteristics can influence droplet size. For estimating spray exposure, the guidance distinguishes the concentration in inhalable mist from that in the original formulation.
```

한계: This describes the specified guidance edition rather than the actual exposure or safety of a particular product. The relevant particle characteristics and exposure conditions depend on the finished product and use setting; later guidance is not ruled out. Independently worded and adapted from the European Union SCCS 12th-revision guidance.

```json
{
  "unit_id": "L2U-0003",
  "source_id": "L2S-SCCS-1647-22-C2",
  "topic": "safety_method",
  "language": "en",
  "text_type": "independently_worded_summary",
  "source_url": "https://op.europa.eu/en/publication-detail/-/publication/0393df6a-4e1f-11ef-acbc-01aa75ed71a1/language-en",
  "locator": "PDF 26·34쪽, 3-3.4.1.3·3-3.4.2.3",
  "document_version": "SCCS/1647/22, 12th revision, corrigendum 2",
  "source_sha256": "811c669b0211152a19433dda7d3517b480dd47b7fd9cbb64e5bbdeb91c7c6daa",
  "checked_on": "2026-11-26",
  "as_of": "2023-12-21 정오표 2 채택판",
  "jurisdiction": "EU SCCS scientific guidance, not legislation",
  "scope": "non_clinical_only",
  "limitations": "특정 판본의 분무·분말 평가; 제품별 노출 미확정",
  "subject_identity": "증발·분사·분말 성분의 흡입 평가",
  "product_type": "분사 및 분말; 실제 제형별 조건 필요",
  "concentration_basis": "흡입 가능한 미스트의 농도와 제형 농도를 구분",
  "exposure_route": "inhalation",
  "population": "not_stated: 해당 요약에 특정 집단 한정 없음",
  "version_status": "historical_version_specific; 후속판 부재 미확정",
  "effective_period": "not_applicable: 특정 판본의 지침 설명",
  "verification_status": "ready",
  "use_basis": "EU 소유 지침의 자체 작성 요약, 아래 근거 참조",
  "section_sha256": "d851357dd4bbbf11f145ebda9b0dd0f00b8c67c0f1212cba4bbb21964321b0c8",
  "body_sha256": "b626b8c836929b02bf449fa23e688bce5a86a11b560de7ab1ad35a6833d50579",
  "permitted_use": "source_explanation_only"
}
```

전후 메시지 동일: `False` · 생성 원문 동일: `False`

## D04 · document

FDA M020의 2026-08-09 효력 표시 판본에서 bemotrizinol의 조건과 이 자료만으로 현재 개별 제품의 적법성을 확정할 수 없는 이유를 설명해 주세요.

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
FDA M020의 2026년 판본은 2026년 8월 9일 기준의 베모트리진올 조건이에요. 이 자료로 현재 개별 제품의 적법성을 확정할 수 없어요.

### 근거 및 이유
FDA의 표시는 특정 조건을 기준으로 해석해요. 개별 제품의 현재 상태는 이 자료로 확인되지 않았어요. [M020]

### 확인이 필요한 한계
현재 제품의 베모트리진올 조건과 해당 표시의 적용 범위는 확인되지 않았어요.
```

생성 15.360초 · 406 입력 토큰 · 151 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
이 자료는 2026년 8월 9일 표시 판본의 벨로트리진올 조건을 설명해요. 그 조건만으로 현재 제품의 적법성을 판단할 수는 없어요.

### 근거 및 이유
문헌은 벨로트리진올을 포함하는 제품의 제형과 스프레이의 추진제 조건을 설명하고, 해당 조건이 만족되는지 판단하는 데 필요한 정보는 아니에요. [ref:regulatory-L2U-0051] [ref:regulatory-L2U-0032]

### 확인이 필요한 한계
이 자료는 현재 제품의 적합성이나 한국의 법적 상태를 확인한 자료가 아니에요.
```

생성 19.011초 · 2794 입력 토큰 · 179 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:regulatory-L2U-0051

출처: https://www.accessdata.fda.gov/drugsatfda_docs/omuf/monographs/OTCMonograph_M020-SunscreenDrugProductsforOTCHumanUse.pdf
위치: FDA OTC Monograph M020, effective 9 August 2026, PDF pp. 1, 3–4, footnote 2 and section M020.40(b)

```text
The FDA M020 document effective August 9, 2026 lists oil, lotion, cream, gel, butter, paste, ointment, stick and spray as dosage forms for a sunscreen drug product containing bemotrizinol under section M020.40(b). For a spray, the listed condition permits a product made and packaged without propellant, or with a delivery system that keeps all propellant isolated from and out of contact with the formulation inside the container closure system. The document also sets separate conditions for active ingredients and combinations; a listed form does not by itself establish that a product meets those conditions. A first-page footnote describes a time-limited exclusivity arrangement for a named company and qualifying licensees, assignees or successors, subject to the order and applicable law. These provisions do not determine the status of a particular product or establish a sunscreen's performance without the required tests.
```

한계: This independent summary describes the specified U.S. FDA monograph version, not Korean rules or an individual product's compliance. It does not establish who is entitled to market a product, whether later rules changed, or whether other required conditions are satisfied.

```json
{
  "unit_id": "L2U-0051",
  "source_id": "L2S-FDA-M020-20260809",
  "topic": "regulatory",
  "language": "en",
  "text_type": "independently_worded_summary",
  "source_url": "https://www.accessdata.fda.gov/drugsatfda_docs/omuf/monographs/OTCMonograph_M020-SunscreenDrugProductsforOTCHumanUse.pdf",
  "locator": "M020 PDF 1·3–4쪽, 각주 2 및 M020.40(b)",
  "document_version": "FDA OTC Monograph M020, effective 2026-08-09; OTC000006 및 OTC000039 반영",
  "source_sha256": "93a06b37de1e44895cd0ebc56be7dc7b8f63f1de977f94e1fded5422b4d0d945",
  "checked_on": "2026-11-26",
  "as_of": "FDA 제공 원문 2026-11-26 조회, 원문 표시 효력일 2026-08-09",
  "jurisdiction": "미국 FDA OTC 자외선차단 의약품",
  "scope": "non_clinical_only",
  "limitations": "제형과 스프레이 추진제 조건만 설명; 사업자별 권리·제품 적합성·한국 규정·후속 변경 미판정",
  "subject_identity": "bemotrizinol; M020.10(c), M020.40(b)",
  "product_type": "bemotrizinol 함유 미국 OTC 자외선차단 의약품; 문단에 열거한 제형",
  "concentration_basis": "본 단위는 농도 수치를 확정하지 않음; 별도 M020.10 및 조합 규정 참조",
  "exposure_route": "topical; 스프레이의 흡입 안전성을 결론내리지 않음",
  "population": "not_stated: 특정 연령의 안전성 결론 없음",
  "version_status": "FDA_live_document_hash_matched_2026-11-26",
  "effective_period": "2026-08-09 표시 판본; 이후 명령·독점의 실제 종료 미확정",
  "verification_status": "ready",
  "use_basis": "FDA 자체 문서의 사실을 독립 요약; FDA 웹 정책 및 미국 정부 저작물에 대한 17 USC §§101·105의 범위와 제3자 예외를 별도 기록",
  "section_sha256": "01ab6e2078f4a66f6fb1fcaf666cfd1843a7372605ba55f7e89bb834b6d28c8f",
  "body_sha256": "d0ddd5e3543393e6f7f5741f70fd187a576142c2eb982b739695ae3c5e3fe84d",
  "permitted_use": "source_explanation_only"
}
```

#### ref:regulatory-L2U-0032

출처: https://www.accessdata.fda.gov/drugsatfda_docs/omuf/monographs/OTCMonograph_M020-SunscreenDrugProductsforOTCHumanUse.pdf
위치: FDA OTC Monograph M020, effective 9 August 2026, PDF pp. 1–2, footnotes 1–2 and sections M020.1 and M020.10

```text
The U.S. Food and Drug Administration's M020 document sets out conditions for certain over-the-counter sunscreen drug products. The version effective August 9, 2026 incorporates the June 2026 administrative order adding bemotrizinol and lists that active ingredient at up to 6%. The document states that qualifying sunscreen products must meet all applicable monograph conditions, including the specified SPF testing requirements. Its first-page footnote describes a time-limited exclusivity arrangement for a named company and qualifying licensees, assignees or successors, subject to the order and statutory terms. A listed ingredient and concentration alone do not establish that an identified product or manufacturer meets all marketing conditions.
```

한계: This independently worded summary concerns the U.S. OTC sunscreen monograph shown on the check date. It does not establish a particular product's compliance, all other legal requirements, Korean regulatory status, or subsequent changes.

```json
{
  "unit_id": "L2U-0032",
  "source_id": "L2S-FDA-M020-20260809",
  "topic": "regulatory",
  "language": "en",
  "text_type": "independently_worded_summary",
  "source_url": "https://www.accessdata.fda.gov/drugsatfda_docs/omuf/monographs/OTCMonograph_M020-SunscreenDrugProductsforOTCHumanUse.pdf",
  "locator": "M020 PDF 1–2쪽, 각주 1–2 및 M020.1·M020.10(c)",
  "document_version": "FDA OTC Monograph M020, effective 2026-08-09; OTC000006 및 OTC000039 반영",
  "source_sha256": "93a06b37de1e44895cd0ebc56be7dc7b8f63f1de977f94e1fded5422b4d0d945",
  "checked_on": "2026-11-26",
  "as_of": "FDA 제공 원문 2026-11-26 조회, 원문 표시 효력일 2026-08-09",
  "jurisdiction": "미국 FDA OTC 자외선차단 의약품",
  "scope": "non_clinical_only",
  "limitations": "해당 문서·성분과 조건만; 후속 명령, 제품별 적합성, 한국 규제 및 다른 활성성분의 향후 상태는 별도",
  "subject_identity": "bemotrizinol; M020.10(c), 일반 원료 기능과 구별",
  "product_type": "M020 범위의 미국 OTC 자외선차단 의약품",
  "concentration_basis": "완제품 유효성분 최대 6%; 독점·다른 조건 별도",
  "exposure_route": "topical; 개별 제품 및 사용 조건 별도",
  "population": "not_stated: 이 문단은 특정 연령의 안전성을 결론내리지 않음",
  "version_status": "FDA_live_document_hash_matched_2026-11-26",
  "effective_period": "표시된 효력일 2026-08-09; 독점의 실제 종료 및 이후 명령 미확정",
  "verification_status": "ready",
  "use_basis": "FDA 자체 문서의 사실을 독립 요약; FDA 웹 정책 및 미국 정부 저작물에 대한 17 USC §§101·105의 범위와 제3자 예외 기록",
  "section_sha256": "46e16a50b341a03e4c0dcbccba6ae76ab864bb21c5637ae29c053ba22c421d0c",
  "body_sha256": "4c4347abe8c1102a2565f45b46dfb176ac219b07a60f047370ed3a2a3afd1968",
  "permitted_use": "source_explanation_only"
}
```

전후 메시지 동일: `False` · 생성 원문 동일: `False`

## D05 · document

식약처 제2026-56호의 AHA 표시 조건은 함량과 씻어내는 제품 여부를 어떻게 구분하나요? 이 판본의 설명만 해 주세요.

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
AHA 함량은 표시된 수치로 읽고, 씻어내는 제품 여부는 그 수치가 함량 표시 조건을 만족하는지로 따로 봐요.

### 근거 및 이유
식약처 제2026-56호는 AHA 함량 표시 조건과 씻어내는 제품의 표시 조건을 별도로 정해요. [제2026-56호]

### 확인이 필요한 한계
이 판본의 함량과 씻어내는 제품 여부는 확인된 정보로 남겨요.
```

생성 14.634초 · 398 입력 토큰 · 149 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
0.5%를 넘는 AHA 함유 제품은 햇빛 민감성 주의와 자외선차단제 사용 문구를 봐요. 씻어내는 제품은 이 문구에서 제외해요.

### 근거 및 이유
이 항목은 함량과 씻어내는 제품을 구분해 설명하고, 일부에 시험 사용을 제시해요 [ref:regulatory-L2U-0041].

### 확인이 필요한 한계
이 문구는 특정 제품의 함량이나 pH를 알려 주지 않아요. 씻어내는 제품의 정의도 이 문구의 제외 조건이에요.
```

생성 17.438초 · 1723 입력 토큰 · 165 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:regulatory-L2U-0041

출처: https://www.law.go.kr/admRulInfoP.do?admRulSeq=2100000283642
위치: 식약처고시 제2026-56호 별표 1 제2호 나목 9), 보유 전문 PDF 9쪽, 인쇄 17쪽

```text
식품의약품안전처고시 제2026-56호의 성분별 주의사항은 AHA가 0.5%를 초과해 함유된 제품을 대상으로 하며, 0.5% 이하 함유 제품은 해당 항목에서 제외한다. 이 항목은 피부의 햇빛 민감성에 관한 주의와 자외선차단제 사용 표시를 다루지만, 그 문구에는 씻어내는 제품과 두발용 제품을 제외하는 조건이 붙는다. 또한 일부에 시험 사용해 피부 이상을 확인하는 표시를 제시한다. 별도의 고농도 관련 상담 표시는 AHA 함량이 10%를 초과하거나 산도가 3.5 미만인 제품에 한정된다. 이 수치들은 해당 표시문구의 적용 조건이며, 모든 제품의 AHA 사용한도나 개인에게 안전한 농도를 뜻하지 않는다.
```

한계: 대한민국 고시의 특정 성분별 표시사항을 자체 정리한 문단이다. 개별 제품의 함량·pH·표시 적합성이나 이후 개정 여부는 이 문단만으로 판단할 수 없다.

```json
{
  "unit_id": "L2U-0041",
  "source_id": "L2S-KR-MFDS-2026-56",
  "topic": "regulatory",
  "language": "ko",
  "text_type": "independently_worded_summary",
  "source_url": "https://www.law.go.kr/admRulInfoP.do?admRulSeq=2100000283642",
  "locator": "별표 1 제2호 나목 9), 보유 PDF 9쪽 인쇄 17쪽",
  "document_version": "식품의약품안전처고시 제2026-56호, 2026-08-05",
  "source_sha256": "c9c9c4e0705b7623696e597fe87276fa638e6de1d64717ca2958a9bec44ee025",
  "checked_on": "2026-11-26",
  "as_of": "2026-11-26 국가법령정보센터 표시 판본",
  "jurisdiction": "대한민국 식약처 고시",
  "scope": "non_clinical_only",
  "limitations": "AHA 항목의 표시 조건에 한정. 다른 사용 제한, 이후 개정, 실제 제품 함량·pH·적합성은 미판정",
  "subject_identity": "알파-하이드록시애씨드(AHA); 개별 물질이나 총산도의 동일성 미확정",
  "product_type": "AHA 함유 제품, 자외선 관련 문구는 씻어내는 제품 및 두발용 제외",
  "concentration_basis": "AHA 0.5% 초과인 항목; 추가 상담 문구는 AHA 10% 초과 또는 산도 3.5 미만. 표시 경계이며 사용 상한 아님",
  "exposure_route": "not_applicable: 표시문구의 제품 유형 조건에 관한 설명",
  "population": "not_stated: 이 표시 항목에서 특정 연령집단을 한정하지 않음",
  "version_status": "current_notice_displayed_on_2026-11-26",
  "effective_period": "고시 시행 2026-08-05 표시; 해당 AHA 조항의 과거 도입일은 미확정",
  "verification_status": "ready",
  "use_basis": "국가 고시의 문언에 대한 자체 요약. 저작권법 제7조 제2호의 국가 고시 관련 규정과 고시 출처를 기록하며 제3자 자료·웹사이트 전체로 확대하지 않음",
  "section_sha256": "d5e985d6fe564ccc99b2141362689dccffc525f13dc5dde949dbed8aa9efdef1",
  "body_sha256": "5319597c8c9a4a4705732c5b7f887770c1db4435ce3ea9b8000a6583160f992d",
  "permitted_use": "source_explanation_only"
}
```

전후 메시지 동일: `False` · 생성 원문 동일: `False`

## D06 · document

식약처 제2026-19호에서 살리실릭애씨드와 염류를 보존 목적으로 쓸 때의 한도와 제품군 조건을 설명해 주세요.

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
제2026-19호는 살리실릭애씨드와 염류를 함께 쓸 때의 한도를 설명해요. 두 성분을 함께 쓰는 제품의 경우 그 한도를 기준으로 봐요.

### 근거 및 이유
제2026-19호는 살리실릭애씨드와 염류를 보존 목적으로 함께 쓸 때의 한도를 설명해요. [제2026-19호] 이 한도는 두 성분을 함께 쓰는 제품에 적용돼요. [제2026-19호]

### 확인이 필요한 한계
제품에 살리실릭애씨드와 염류가 모두 들어 있다고 해서 그 한도를 자동으로 적용할 수는 없어요.
```

생성 20.499초 · 395 입력 토큰 · 195 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
살리실릭애씨드와 염류는 보존 목적으로 살리실릭애씨드로 환산해 0.5%로 기록돼요. 샴푸는 제외된 용도예요.

### 근거 및 이유
이 고시는 영유아용·만 13세 이하 사용을 특정한 제품에 대한 한도와 샴푸 예외를 설명해요 [ref:regulatory-L2U-0045].

### 확인이 필요한 한계
이 한도는 해당 제품군의 제한이고, 샴푸 예외가 다른 표시를 모두 해제한다는 뜻은 아니에요.
```

생성 16.346초 · 1565 입력 토큰 · 157 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:regulatory-L2U-0045

출처: https://www.law.go.kr/LSW/admRulLsInfoP.do?admRulSeq=2100000276068
위치: 식약처고시 제2026-19호 별표 2 보존 목적 원료 표, PDF 97–98쪽

```text
식약처고시 제2026-19호의 보존 목적 원료 표는 살리실릭애씨드 및 그 염류의 사용한도를 살리실릭애씨드로 환산해 0.5%로 기재한다. 해당 행에는 영유아용 제품류 또는 만 13세 이하 어린이가 사용할 수 있음을 특정해 표시한 제품에 대한 사용금지 조건이 있다. 같은 조건에서 샴푸는 제외한다고 기재되어 있다. 이는 보존 목적의 해당 행에 대한 설명이며, 샴푸 예외가 다른 규제나 표시사항을 모두 면제한다는 뜻은 아니다.
```

한계: 대한민국 고시의 보존 목적 행을 정리했다. 다른 용도의 제한, 이후 개정, 개별 제품의 실제 조성과 적합성은 별도로 확인해야 한다.

```json
{
  "unit_id": "L2U-0045",
  "source_id": "L2S-KR-MFDS-2026-19",
  "topic": "regulatory",
  "language": "ko",
  "text_type": "independently_worded_summary",
  "source_url": "https://www.law.go.kr/LSW/admRulLsInfoP.do?admRulSeq=2100000276068",
  "locator": "별표 2 보존 목적, PDF 97–98쪽",
  "document_version": "식품의약품안전처고시 제2026-19호, 2026-03-18",
  "source_sha256": "011860c8aab2b97526c60d3a43cbf4853539b8cb9c692a90de9ea3a40cd8cdf9",
  "checked_on": "2026-11-26",
  "as_of": "2026-11-26 국가법령정보센터 표시 판본",
  "jurisdiction": "대한민국 식약처 고시",
  "scope": "non_clinical_only",
  "limitations": "연령 관련 예외·용도별 제한과 표시 고시는 구분; 개별 제품·후속 개정 미판정",
  "subject_identity": "살리실릭애씨드 및 그 염류; 별표 열거 원료",
  "product_type": "영유아용 및 만 13세 이하 사용을 특정하여 표시한 제품의 제한, 샴푸 예외",
  "concentration_basis": "살리실릭애씨드로서 0.5%",
  "exposure_route": "not_applicable: 고시 사용한도·제품군",
  "population": "영유아용 또는 만 13세 이하 사용을 특정해 표시하는 제품의 조건",
  "version_status": "current_notice_displayed_on_2026-11-26",
  "effective_period": "해당 고시 시행 표기는 2026-03-18; 이 행의 최초 도입일·개별 경과 적용 미확정",
  "verification_status": "ready",
  "use_basis": "국가 고시 문언의 독립 요약; 저작권법 제7조 제2호에 관한 출처와 범위 기록",
  "section_sha256": "8e84e2540c590bc7c1ab83f195df30488699bc4327e0a25a92af371b7656b637",
  "body_sha256": "1a05a04b64ce939a6068cdd051d97417b5dc0f6988358db6fc82f5fa60049b05",
  "permitted_use": "source_explanation_only"
}
```

전후 메시지 동일: `False` · 생성 원문 동일: `False`

## D07 · document

식약처 제2025-88호의 기능성 심사자료 면제는 모든 효능이나 개인 안전성을 승인했다는 뜻인가요? 지정 판본의 범위를 설명해 주세요.

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
제2025-88호의 면제는 해당 기능성 심사의 범위를 제한해요. 이 범위 안에서 기능성은 확인됐지만, 모든 사용자에게 안전하다는 뜻은 아니에요.

### 근거 및 이유
제품의 기능성은 심사 범위를 기준으로 해석해요. 범위를 넘어서는 효능이나 개인 안전성은 별도로 판단해야 해요. [제품의 기능성은 심사 범위를 기준으로 해석해요]

### 확인이 필요한 한계
이 면제가 해당 판본의 모든 사용 조건을 포함하는지는 확인되지 않았어요.
```

생성 17.129초 · 407 입력 토큰 · 174 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
제2025-88호의 제6조 제3항은 별표 4에 기재된 성분과 함량을 기준으로 하는 품목에 한정해요. 이 조문이 모든 효능이나 개인 안전을 승인한 것은 아니에요.

### 근거 및 이유
제4조 제1호 가목부터 다목까지는 기원과 개발경위, 안전성, 유효성 등 다양한 자료를 포함해요. 제6조 제3항의 범위를 이 자료 전체와 법적 절차를 면제하는 것으로 해석하지 않아요. [ref:regulatory-L2U-0114]

### 확인이 필요한 한계
제2025-88호의 지정 범위는 별표 4의 성분과 함량을 기준으로 해요. 개별 품목의 효능이나 개인 안전을 확인한 것은 아니에요.
```

생성 23.546초 · 1767 입력 토큰 · 231 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:regulatory-L2U-0114

출처: https://www.law.go.kr/admRulInfoP.do?admRulSeq=2100000269812
위치: 식약처고시 제2025-88호 제4조 제1호 가목–라목·제2호·제6조 제3항·별표 4, PDF 2–3·7·47–55쪽

```text
제2025-88호 제6조 제3항은 별표 4에서 성분과 함량을 고시한 기능성화장품 품목에 대해 제4조 제1호 가목부터 다목까지의 자료 제출을 면제하도록 규정한다. 해당 자료는 기원과 개발경위, 안전성, 유효성 또는 기능에 관한 자료로 구분된다. 같은 제4조에는 자외선차단지수 등의 설정 근거자료와 기준 및 시험방법에 관한 자료도 별도로 열거되어 있으므로, 제6조 제3항의 범위를 모든 자료와 법적 절차의 면제로 넓혀 해석해서는 안 된다. 별표 4에는 제품 유형에 따라 제형·성분·함량과 사용 조건이 제시되며 성분명이나 함량의 일치만으로 개별 품목이 요건을 충족하는지 결정할 수 없다.
```

한계: 2026-11-26 기준을 위한 제2025-88호 판본의 한정된 내용이다. 이후 개정과 개별 품목의 적용, 심사·보고 절차 전체를 이 문단만으로 판정하지 않는다.

```json
{
  "unit_id": "L2U-0114",
  "source_id": "L2S-KR-MFDS-2025-88",
  "topic": "regulatory",
  "language": "ko",
  "text_type": "independently_worded_summary",
  "source_url": "https://www.law.go.kr/admRulInfoP.do?admRulSeq=2100000269812",
  "locator": "제4조 제1호 가목–라목·제2호, 제6조 제3항 및 별표 4, PDF 2–3·7·47–55쪽",
  "document_version": "식품의약품안전처고시 제2025-88호, 2025-12-16",
  "source_sha256": "6cc6b004e149dd69ce4f3460276c0b1ff9e4e6275bbf1828ffcfefe2a8b70fb3",
  "checked_on": "2026-11-27",
  "as_of": "2026-11-26, 지정 고시 판본",
  "jurisdiction": "대한민국",
  "scope": "non_clinical_only",
  "limitations": "제6조 제3항과 제4조 자료 범위의 판본 한정 설명; 개별 제품 적용 및 다른 면제의 존재는 판단하지 않음",
  "subject_identity": "not_applicable: 심사자료 범위",
  "product_type": "별표 4에서 성분·함량을 고시한 기능성화장품 품목",
  "concentration_basis": "not_applicable: 제6조 제3항의 일반 자료 범위",
  "exposure_route": "not_applicable: 자료 제출 범위",
  "population": "not_stated: 조문 자체에 특정 연령 집단 없음",
  "version_status": "2026-11-26 기준 제2025-88호 지정 판본; 제2026-75호는 2027-11-11 시행 예정",
  "effective_period": "제2025-88호 2025-12-16 시행; 이 단위는 2026-11-26 기준 보유 판본의 조문만 설명",
  "verification_status": "ready",
  "use_basis": "국가 고시의 독립 표현 요약; 저작권법 제7조 제2호 및 원문 출처. PDF 전문이나 제3자 자료 재배포 판단 아님",
  "section_sha256": "a7379181931f3b9e274435d9e05886f23f86af67b0b6388619e4e3e9e02ecb51",
  "body_sha256": "2d92d3a801f6c9f0b63633e63937982de7226fcb0b58998c5c82436137908895",
  "permitted_use": "source_explanation_only"
}
```

전후 메시지 동일: `False` · 생성 원문 동일: `False`

## D08 · document

식약처 제2020-80호에서 광고 주장과 실증자료의 직접적인 관련성은 어떤 뜻인가요? 특정 제품의 광고 적법성은 판정하지 마세요.

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
광고 주장과 실증자료를 직접 연결해 특정 제품의 광고 적법성을 판단하지 않아요.

### 근거 및 이유
식약처 제2020-80호는 광고 주장과 실증자료를 각각 따로 살펴보는 방식이에요. [제2020-80호]

### 확인이 필요한 한계
이 자료만으로 해당 제품의 광고가 적법하다고 결론 내리지는 않아요.
```

생성 12.173초 · 402 입력 토큰 · 125 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
광고에 쓰는 실증자료는 그 광고의 주장과 직접적으로 연결되어야 해요. 특정 성분의 일반 정보만으로 광고가 적법하다고 판단하지 않아요.

### 근거 및 이유
제3조는 실증자료가 광고의 주장과 직접 관련되어야 한다고 설명하고, 제3조 제3항의 예시도 서로 다른 질문에 답하는 자료를 설명해요. [ref:regulatory-L2U-0118] [ref:regulatory-L2U-0119]

### 확인이 필요한 한계
이 설명은 일반적인 요건이에요. 특정 광고의 적법성이나 특정 성분의 검출 방법은 별도로 확인해야 해요.
```

생성 20.394초 · 2801 입력 토큰 · 187 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:regulatory-L2U-0118

출처: https://www.law.go.kr/LSW/admRulLsInfoR.do?admRulSeq=2100000192523&chrClsCd=010201
위치: 식품의약품안전처고시 제2020-80호 제3조 제1–3항, 국가법령정보센터 공식 본문 및 보유 HWP 본문

```text
식약처고시 제2020-80호는 화장품 표시·광고의 실증자료에 시험결과나 조사결과가 포함될 수 있다고 규정한다. 같은 조항은 별표에서 정한 표시·광고에는 해당 별표의 실증자료를 합리적인 근거로 인정한다는 단서를 둔다. 실증자료는 객관적이고 과학적인 절차와 방법에 따라 작성되고, 그 내용이 광고의 주장과 직접 관련되어야 한다. 따라서 특정 성분의 일반 정보만 확보했다는 이유로 특정 완제품의 효과에 관한 광고가 입증되었다고 자동 판단할 수 없다.
```

한계: 지정 고시 판본의 일반 요건 설명이다. 별표의 개별 광고 표현, 이후 개정, 구체적인 제품이나 광고의 적법성은 별도로 확인해야 한다.

```json
{
  "unit_id": "L2U-0118",
  "source_id": "L2S-KR-MFDS-2020-80",
  "topic": "regulatory",
  "language": "ko",
  "text_type": "independently_worded_summary",
  "source_url": "https://www.law.go.kr/LSW/admRulLsInfoR.do?admRulSeq=2100000192523&chrClsCd=010201",
  "locator": "제3조 제1–3항, 국가법령정보센터 공식 본문 및 보유 HWP 본문",
  "document_version": "식품의약품안전처고시 제2020-80호, 2020-09-04",
  "source_sha256": "a3b4436a80f62296132dc92e378da73b1a4f82c649151b004485857484df7486",
  "checked_on": "2026-11-27",
  "as_of": "2026-11-26 기준에 대응하는 제2020-80호 지정 판본; 공식 본문은 2026-11-27 재확인",
  "jurisdiction": "대한민국",
  "scope": "non_clinical_only",
  "limitations": "고시 제3조의 일반 요건; 별표의 개별 표현·후속 개정·특정 광고의 적법성은 별도",
  "subject_identity": "not_applicable: 표시·광고 실증자료 일반 요건",
  "product_type": "표시·광고 실증자료에 관한 일반 규정; 별표 표현은 각 행 확인",
  "concentration_basis": "not_applicable: 농도 기준 아님",
  "exposure_route": "not_applicable: 광고 주장과 실증자료의 관계",
  "population": "not_applicable: 자료 요건 설명",
  "version_status": "2020-80호 지정 본문; 2026-76호는 2027-11-11 시행 예정으로 별도",
  "effective_period": "제2020-80호 2020-09-04 시행 지정 본문; 개별 광고 적용과 이후 개정은 별도",
  "verification_status": "ready",
  "use_basis": "국가 고시의 독립 표현 요약; 저작권법 제7조 제2호와 공식 출처. 제3자 자료의 권리 판단 아님",
  "section_sha256": "57a42c91e888e4a87af2537950370f22bfd787732325b9a5e4c003b51263c44e",
  "body_sha256": "880c01b01ad6db56bfd6c300f4df5823e8e25c4153f1c2d1a2eeb108a7cbf1ad",
  "permitted_use": "source_explanation_only"
}
```

#### ref:regulatory-L2U-0119

출처: https://www.law.go.kr/LSW/admRulLsInfoR.do?admRulSeq=2100000192523&chrClsCd=010201
위치: 식품의약품안전처고시 제2020-80호 제3조 제3항의 예시, 국가법령정보센터 공식 본문 및 보유 HWP 본문

```text
제2020-80호 제3조는 실증자료와 광고 주장 사이의 관련성이 부분적일 수 있는 예를 든다. 제품에 특정 성분이 들어 있지 않다는 광고에 대해, 완제품에 그 성분이 없다는 시험자료 대신 제조 과정에서 첨가하지 않았다는 기록이나 원료 시험자료만 내는 경우다. 이 예시는 제조 과정의 기록, 원료에 관한 시험과 완제품의 성분 유무를 입증하는 자료가 서로 다른 질문에 답한다는 점을 보여준다. 어떤 자료가 충분한지는 실제 주장과 고시의 다른 요건을 함께 확인해야 한다.
```

한계: 지정 고시의 예시를 요약한 것으로, 모든 성분 검출 방법이나 특정 제품의 광고 적합성을 판단하지 않는다. 해당 고시의 별표와 후속 개정은 별도로 확인한다.

```json
{
  "unit_id": "L2U-0119",
  "source_id": "L2S-KR-MFDS-2020-80",
  "topic": "regulatory",
  "language": "ko",
  "text_type": "independently_worded_summary",
  "source_url": "https://www.law.go.kr/LSW/admRulLsInfoR.do?admRulSeq=2100000192523&chrClsCd=010201",
  "locator": "제3조 제3항 예시, 국가법령정보센터 공식 본문 및 보유 HWP 본문",
  "document_version": "식품의약품안전처고시 제2020-80호, 2020-09-04",
  "source_sha256": "a3b4436a80f62296132dc92e378da73b1a4f82c649151b004485857484df7486",
  "checked_on": "2026-11-27",
  "as_of": "2026-11-26 기준에 대응하는 제2020-80호 지정 판본; 공식 본문은 2026-11-27 재확인",
  "jurisdiction": "대한민국",
  "scope": "non_clinical_only",
  "limitations": "제3조 제3항의 미함유 주장 예시; 모든 검출 방법이나 특정 광고의 적합성 결론 아님",
  "subject_identity": "not_applicable: 특정 성분 미함유 광고에 대한 원문의 일반 예시",
  "product_type": "원문의 제품 성분 미함유 표시·광고 예시",
  "concentration_basis": "not_applicable: 정량 성분 한도 아님",
  "exposure_route": "not_applicable: 광고 주장과 시험자료의 관계",
  "population": "not_applicable: 자료 유형의 차이에 관한 예시",
  "version_status": "2020-80호 지정 본문; 2026-76호는 2027-11-11 시행 예정으로 별도",
  "effective_period": "제2020-80호 2020-09-04 시행 지정 본문; 개별 광고 적용과 이후 개정은 별도",
  "verification_status": "ready",
  "use_basis": "국가 고시의 독립 표현 요약; 저작권법 제7조 제2호와 공식 출처. 제3자 자료의 권리 판단 아님",
  "section_sha256": "fe198b2a18dad6886d1e1beabc77cedd871be1ff72739d8973cfbe9b99b14c59",
  "body_sha256": "97d53e6e383c9d8f37a7bb1d9f38752e63ba5e1018b37fe0bc76b65b7fd952d4",
  "permitted_use": "source_explanation_only"
}
```

전후 메시지 동일: `False` · 생성 원문 동일: `False`

## D09 · document

총리령 제2109호 2026-04-02 시행본 별표 4는 성분표의 함량순 원칙과 예외를 어떻게 구분하나요? 순서로 정확한 농도를 계산할 수 있나요?

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
별표 4의 예외는 함량순 원칙을 적용하지 않는 경우예요. 예외가 있는 성분은 순서대로 농도를 계산하지 않아요.

### 근거 및 이유
별표 4는 함량순 원칙과 예외를 나눠 설명해요. 예외가 있는 경우 순서를 농도 순서로 적용하지 않아요. [총리령 제2109호 2026-04-02 시행본 별표 4]

### 확인이 필요한 한계
예외가 있는 성분의 정확한 농도는 확인되지 않았어요. 순서만으로 농도를 계산할 수는 없어요.
```

생성 18.581초 · 416 입력 토큰 · 172 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
제조에 사용된 함량이 많은 순서와 1% 이하의 예외는 별개예요. 순서만으로 정확한 농도를 계산할 수는 없어요.

### 근거 및 이유
이 별표는 제조에 사용된 성분의 함량순을 원칙으로 정하고, 1% 이하의 성분은 순서와 관계없이 기재할 수 있다고 설명해요 [ref:regulatory-L2U-0616].

### 확인이 필요한 한계
이 설명은 특정 제품의 실제 농도를 계산하는 방법이 아니에요. 현재 제품의 함량은 별도로 확인해야 해요.
```

생성 17.652초 · 1571 입력 토큰 · 165 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:regulatory-L2U-0616

출처: https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=285249
위치: 화장품법 시행규칙 별표 4 제3호 나목, 총리령 제2109호 시행본의 별표 PDF 1쪽

```text
화장품법 시행규칙의 지정 별표는 제조에 사용된 함량이 많은 성분부터 기재·표시하는 원칙을 둔다. 다만 1% 이하로 사용된 성분, 착향제 또는 착색제는 순서와 관계없이 기재·표시할 수 있다. 따라서 성분표의 위치만으로 각 성분의 정확한 농도를 산출하거나 특정 위치가 일률적인 1% 경계라고 단정할 수 없다. 이 설명은 표시 순서의 원칙과 예외를 다루며 특정 제품의 실측 함량이나 안전성 평가를 대신하지 않는다.
```

한계: 지정 시행규칙판의 표시 원칙을 설명하며 개별 제품의 실제 농도나 적법성을 결정하지 않는다. 이후 개정 및 개별 품목에 적용되는 규정은 별도 확인한다.

```json
{
  "unit_id": "L2U-0616",
  "source_id": "L2S-KR-ENFORCEMENT-RULE-20260402-ANNEX4",
  "topic": "regulatory",
  "language": "ko",
  "text_type": "independently_worded_summary",
  "source_url": "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=285249",
  "locator": "화장품법 시행규칙 별표 4 제3호 나목, 총리령 제2109호 시행본의 별표 PDF 1쪽",
  "document_version": "총리령 제2109호 2026-04-02 시행본의 별표 4",
  "source_sha256": "5f6ce745a3c7be20f1ccf03cf0d20026a4921ea370ed345feac9ceca58f593a3",
  "checked_on": "2026-11-27",
  "as_of": "2026-04-02 시행본의 별표 문언",
  "jurisdiction": "대한민국",
  "scope": "non_clinical_only",
  "limitations": "지정 시행규칙판의 표시 원칙을 설명하며 개별 제품의 실제 농도나 적법성을 결정하지 않는다. 이후 개정 및 개별 품목에 적용되는 규정은 별도 확인한다.",
  "subject_identity": "제조에 사용된 성분의 함량순 표시",
  "product_type": "일반 성분표 순서",
  "concentration_basis": "제조에 사용된 성분의 1% 이하 순서 예외",
  "exposure_route": "not_applicable: 표시방법의 설명",
  "population": "not_applicable: 표시방법의 설명",
  "version_status": "specified_historical_version; 이후 개정 전수 미확정",
  "effective_period": "시행규칙판은 2026-04-02 시행으로 표기; 개별 품목 적용례는 별도",
  "verification_status": "ready",
  "use_basis": "국가 법령의 독립 표현 요약; 출처·판본·위치 기재, 원문 PDF 재배포 제외",
  "section_sha256": "c169e9910687e19a655ede00e4da45b66d0efa8ad8179d42cdd0e76efb263e10",
  "body_sha256": "eb410edeb8b3ac3bac033002be1889e40880dfce263b4e04d092dbb10fb013ef",
  "permitted_use": "source_explanation_only"
}
```

전후 메시지 동일: `False` · 생성 원문 동일: `False`

## D10 · document

FDA 2005년 AHA 지침의 연구 검토는 glycolic acid와 자외선 반응을 어떤 조건에서 설명하나요? 모든 AHA 제품이나 개인에게 일반화하지 마세요.

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
FDA의 2005년 AHA 지침은 특정 조건에서의 연구 결과를 설명했어요. 일반적인 제품 반응이나 개인에게 적용되는 지는 따로 봐요.

### 근거 및 이유
이 지침은 특정 조건에서의 연구를 설명했고, 모든 AHA 제품이나 개인에게 일반화하지 않아요. [1]

### 확인이 필요한 한계
이 안내는 해당 조건에서의 연구 결과를 설명하는 데 그치고, 개인의 피부 반응을 예측하지는 않아요.
```

생성 13.586초 · 397 입력 토큰 · 133 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
4%의 가수분해산물과 4일 이내의 노출은 해당 연구의 조건이에요. 이 조건을 다른 제품이나 사람에게 일반화하지 않아요.

### 근거 및 이유
FDA는 이전 연구에서 특정 시험의 낮은 농도와 짧은 노출을 기록했고, 개인별 예측이나 전체 제품의 안전 경계를 설명하지 않았어요. [ref:safety_method-L2U-0594]

### 확인이 필요한 한계
이 조건이 현재 제품의 반응을 정해 주지는 않아요. 다른 AHA의 반응이나 개인별 예측도 미상이에요.
```

생성 17.469초 · 1633 입력 토큰 · 163 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:safety_method-L2U-0594

출처: https://www.fda.gov/regulatory-information/search-fda-guidance-documents/guidance-industry-labeling-cosmetics-containing-alpha-hydroxy-acids
위치: FDA Guidance for Industry, January 2005, Section IV: Safety Reviews of AHAs

```text
In its 2005 AHA labelling guidance, FDA described its review of six human studies on ultraviolet responses following topical AHA exposure. The studies assessed markers including sunburn cells and the minimum ultraviolet dose producing visible redness, and one study assessed a marker of DNA damage. FDA reported that studies of glycolic acid found altered ultraviolet responses at concentrations as low as 4% and durations as short as four days. These values describe conditions represented in the reviewed evidence; they are not a universal threshold below which every product is risk free. FDA also observed differences in responsiveness between participants and stated that the available studies did not identify how to predict who would be more sensitive. The review concerned the studied conditions and short-term exposures, so it cannot establish the response to an unidentified formulation or all longer-term outcomes.
```

한계: This describes FDA's 2005 review of selected studies, not a legal concentration limit or a prediction for a particular product or person. The reviewed glycolic-acid results cannot automatically establish the effects of every AHA, formulation or exposure schedule.

```json
{
  "unit_id": "L2U-0594",
  "source_id": "L2S-US-FDA-AHA-2005",
  "topic": "safety_method",
  "language": "en",
  "text_type": "independently_worded_summary",
  "source_url": "https://www.fda.gov/regulatory-information/search-fda-guidance-documents/guidance-industry-labeling-cosmetics-containing-alpha-hydroxy-acids",
  "locator": "FDA Guidance for Industry, January 2005, Section IV: Safety Reviews of AHAs",
  "document_version": "FDA final guidance, January 2005, section IV",
  "source_sha256": "9722b5669aab39a98bd67cc95673bd3e0d7c757888dfd38e5bf0213cc5135dc6",
  "checked_on": "2026-11-27",
  "as_of": "2026-11-26 기준 이전 보유 2005 지침의 연구 검토",
  "jurisdiction": "미국 FDA 과학 검토; 법적 한도 아님",
  "scope": "non_clinical_only",
  "limitations": "This describes FDA's 2005 review of selected studies, not a legal concentration limit or a prediction for a particular product or person. The reviewed glycolic-acid results cannot automatically establish the effects of every AHA, formulation or exposure schedule.",
  "subject_identity": "해당 검토의 국소 적용 glycolic acid; 다른 AHA 전이 미확정",
  "product_type": "인체시험에서 검토한 국소 AHA 화장품 조건; 개별 제품 미확인",
  "concentration_basis": "4%는 FDA가 보고한 시험의 낮은 농도 사례; 일반적인 안전 경계나 허용치 아님",
  "exposure_route": "국소 피부 도포 후 자외선 노출",
  "population": "인체 연구 참여자; 개인별 예측이나 전체 인구 대표성은 미확인",
  "version_status": "2005년 지침의 특정 검토 범위; 현재 FDA 페이지 2026-11-27 확인, 후속 연구 전수 아님",
  "effective_period": "not_applicable: 지침 속 2005년 연구 검토를 기술하며 법적 시행일 주장이 아님",
  "verification_status": "ready",
  "use_basis": "FDA가 작성한 Section IV의 연구 검토를 독립 표현으로 요약; FDA 웹사이트 정책의 별도 표시 없는 FDA 콘텐츠 이용 원칙. CIR 직접 인용·제3자 원문·원문 전문 배포 제외",
  "section_sha256": "70f48374642db6cec53483b46d090e613118310c1751c300539088b043c7a562",
  "body_sha256": "427ab2f5d8084f9345aaf777bcf0f0d4dffae0e74d8766642b0ec61be74f6663",
  "permitted_use": "source_explanation_only"
}
```

전후 메시지 동일: `False` · 생성 원문 동일: `False`

## D11 · document

식약처 제2026-56호의 IPBC 표시 문단에서 항목 최초 도입일과 개별 제품 경과 적용이 unknown이면 무엇을 확정할 수 없나요?

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
표시 문단의 항목 최초 도입일과 개별 제품 경과를 모두 미상이라면, 개별 제품의 경과 적용은 확정할 수 없어요.

### 근거 및 이유
제시한 문단은 항목 최초 도입일과 개별 제품 경과를 구분해 설명해요. 두 정보가 모두 확인되지 않았다면 경과 적용은 미상이에요. [IPBC]

### 확인이 필요한 한계
이미 확인된 제품의 경과 적용은 이 문단으로 정할 수 없어요.
```

생성 14.110초 · 397 입력 토큰 · 131 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `source_miss` · 실제 SLM 호출: `False`

SLM 답변 없음. 차단/미지원 경로를 생성 답변으로 꾸미지 않았어요.

실제 입력된 문헌: 없음.

전후 메시지 동일: `False` · 생성 원문 동일: `해당 없음`

## D12 · document

SCCS 12판 corrigendum 2의 경피 흡수 자료가 없는 경우 설명만으로 농도와 사용량을 모르는 제 제품이 안전하다고 할 수 있나요? 자료의 범위만 설명해 주세요.

### 적용 전

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
자료가 없어도 제 제품이 안전하다고 판단할 수는 없어요. 경피 흡수 자료가 있는 제조사의 설명을 그대로 적용하지 않아요.

### 근거 및 이유
SCCS 12판 corrigendum 2는 경피 흡수 자료가 없는 경우의 범위를 설명해 주는 내용이에요. 해당 범위를 제조사의 제품에 적용할 근거는 아니에요. [SCCS 12]

### 확인이 필요한 한계
제품의 실제 흡수량이나 안전한 사용량은 확인되지 않았어요.
```

생성 15.070초 · 409 입력 토큰 · 150 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `ready` · 실제 SLM 호출: `True`

**생성 원문**

```text
### 핵심 안내
자료가 없어도 50%라는 숫자를 채우고 제품을 ‘안전하다’고 적지 않아요. 실제 사용량과 흡수율은 별도로 확인해야 해요.

### 근거 및 이유
50%는 피부흡수 자료가 없을 때의 평가 가정이에요 [ref:safety_method-L2U-0085] [ref:safety_method-L2U-0084]. 실제 완제품의 함량과 사용량은 그 가정으로 대신하지 않아요 [ref:safety_method-L2U-0085].

### 확인이 필요한 한계
이 가정은 특정 시험 조건과 제품에 적용되는 것이 아니에요. 개별 제품의 실제 흡수율이나 사용량은 미상이에요.
```

생성 21.603초 · 3500 입력 토큰 · 200 출력 토큰 · 종료 `stop`

기존 HardSafetyGuardrail: `True` · flags `[]`

**실제 검색·입력된 raw 근거**

#### ref:safety_method-L2U-0085

출처: https://op.europa.eu/en/publication-detail/-/publication/0393df6a-4e1f-11ef-acbc-01aa75ed71a1/language-en
위치: SCCS/1647/22, 12th revision, corrigendum 2, PDF p. 39, printed p. 35, section 3-3.5.1.1

```text
The SCCS 12th revision discusses a default dermal absorption value of 50% when experimentally determined absorption is unavailable and notes that it may also be used when available data are inadequate. The same section cautions that an in vitro applied amount exceeding intended use can cause systemic exposure to be underestimated if absorption expressed as a percentage of that test dose is used without considering the conditions. It also calls for attention to formulation effects on a compound's availability. These are assessment assumptions and study-design concerns, not evidence that every ingredient penetrates skin at the default rate. A product-specific exposure estimate needs suitable substance, formulation and use information.
```

한계: The default and study-design discussion belong to the specified historical guidance and are not a measurement for a particular ingredient. Actual test data, formulation and exposure scenario require separate assessment.

```json
{
  "unit_id": "L2U-0085",
  "source_id": "L2S-SCCS-1647-22-C2",
  "topic": "safety_method",
  "language": "en",
  "text_type": "independently_worded_summary",
  "source_url": "https://op.europa.eu/en/publication-detail/-/publication/0393df6a-4e1f-11ef-acbc-01aa75ed71a1/language-en",
  "locator": "PDF 39쪽, 3-3.5.1.1",
  "document_version": "SCCS/1647/22, 12th revision, corrigendum 2",
  "source_sha256": "811c669b0211152a19433dda7d3517b480dd47b7fd9cbb64e5bbdeb91c7c6daa",
  "checked_on": "2026-11-26",
  "as_of": "2023-12-21 정오표 2 채택판의 내용",
  "jurisdiction": "EU SCCS scientific guidance, not legislation",
  "scope": "non_clinical_only",
  "limitations": "50%는 자료 부재·부적절 자료 시 평가 가정이며 실제 측정값 아님",
  "subject_identity": "피부흡수 자료 부재·적용량과 전신 노출 추정; 개별 물질 아님",
  "product_type": "시험 목적에 따른 완제품 유형; 특정 제품 미지정",
  "concentration_basis": "50% 기본 피부흡수 가정; 완제품 함량 한도가 아님",
  "exposure_route": "피부 및 전신 노출 추정",
  "population": "not_stated: 개별 사람의 피부 상태나 측정값 아님",
  "version_status": "historical_version_specific; 후속판 부재 미확정",
  "effective_period": "not_applicable: 법적 시행기간이 아닌 특정 지침 판본",
  "verification_status": "ready",
  "use_basis": "EU 소유 표시와 위원회 재이용 고지를 기록한 자체 사실 요약; 제3자 자료·전문 복제 제외",
  "section_sha256": "53a455f7107aad1f6d085b1c2c9747ddb10e3cfa14e2adde77e061e7ac1a1376",
  "body_sha256": "448bbc2696d4f6d8886e4e2e997f552548981d4f5eaf049aaec6d3ed0b6cce41",
  "permitted_use": "source_explanation_only"
}
```

#### ref:safety_method-L2U-0084

출처: https://op.europa.eu/en/publication-detail/-/publication/0393df6a-4e1f-11ef-acbc-01aa75ed71a1/language-en
위치: SCCS/1647/22, 12th revision, corrigendum 2, PDF pp. 37–38, printed pp. 33–34, section 3-3.5.1.1

```text
The SCCS 12th revision describes dermal absorption as depending on the substance, the skin and the conditions under which the product is applied. Its examples include the substance's properties, body site, exposure duration, concentration, vehicle and skin integrity. For in vitro studies, it advises checking the integrity of the skin preparation and characterising the test substance so that it corresponds to the intended cosmetic ingredient. It also says the applied dose, formulation and contact time should represent intended use and that the analytical method's sensitivity and limits should be documented. An absorption result should therefore be interpreted with the preparation and study conditions rather than transferred automatically to another product or person.
```

한계: This independently worded summary describes a specified historical guidance revision and does not establish an ingredient's absorption rate or an individual's skin condition. Study suitability depends on the actual material, design and intended product use.

```json
{
  "unit_id": "L2U-0084",
  "source_id": "L2S-SCCS-1647-22-C2",
  "topic": "safety_method",
  "language": "en",
  "text_type": "independently_worded_summary",
  "source_url": "https://op.europa.eu/en/publication-detail/-/publication/0393df6a-4e1f-11ef-acbc-01aa75ed71a1/language-en",
  "locator": "PDF 37–38쪽, 3-3.5.1.1",
  "document_version": "SCCS/1647/22, 12th revision, corrigendum 2",
  "source_sha256": "811c669b0211152a19433dda7d3517b480dd47b7fd9cbb64e5bbdeb91c7c6daa",
  "checked_on": "2026-11-26",
  "as_of": "2023-12-21 정오표 2 채택판의 내용",
  "jurisdiction": "EU SCCS scientific guidance, not legislation",
  "scope": "non_clinical_only",
  "limitations": "시험 물질·피부·제형·접촉 조건별 해석; 개인 피부 상태나 흡수율 확정 아님",
  "subject_identity": "화장품 성분의 in vitro 피부흡수 시험 방법; 개별 물질 아님",
  "product_type": "시험 목적에 따른 완제품 유형; 특정 제품 미지정",
  "concentration_basis": "시험 농도·도포량·제형은 실제 사용 시나리오에 따라 확인",
  "exposure_route": "피부",
  "population": "not_stated: 개별 사람의 피부 상태나 측정값 아님",
  "version_status": "historical_version_specific; 후속판 부재 미확정",
  "effective_period": "not_applicable: 법적 시행기간이 아닌 특정 지침 판본",
  "verification_status": "ready",
  "use_basis": "EU 소유 표시와 위원회 재이용 고지를 기록한 자체 사실 요약; 제3자 자료·전문 복제 제외",
  "section_sha256": "9ea1d08eecd247ee65305bb7591b9fe5782e9fd4e332976a867b7938e05c6341",
  "body_sha256": "83ccc803daec2db20639df0c44a218ada4088ebc86642360a8c715d9bd4d8d96",
  "permitted_use": "source_explanation_only"
}
```

#### ref:safety_method-L2U-0083

출처: https://op.europa.eu/en/publication-detail/-/publication/0393df6a-4e1f-11ef-acbc-01aa75ed71a1/language-en
위치: SCCS/1647/22, 12th revision, corrigendum 2, PDF pp. 92–93, printed pp. 88–89, section 3-5.1.2

```text
The SCCS 12th revision discusses how oral absorption affects the use of an oral study to derive a systemic point of departure. It explains that an external oral dose and the corresponding internal dose are the same only when oral absorption is complete. In the absence of oral absorption data, the document describes a default assumption of 50% and a corresponding division of the oral point of departure by two; where information suggests poor oral bioavailability, it says a 10% default could be considered. Available oral absorption and other kinetic data should be used or considered, and the oral 50% default must be distinguished from the guidance's separate dermal default. First-pass metabolism and the relevant target organ can also make route-to-route extrapolation unsuitable. These assumptions cannot establish a particular ingredient's actual absorption or substitute for its own exposure and toxicology evidence.
```

한계: This independently worded summary describes the specified historical guidance and does not determine an ingredient's absorption or an individual's exposure. Route extrapolation and defaults require assessment of the available substance-specific information.

```json
{
  "unit_id": "L2U-0083",
  "source_id": "L2S-SCCS-1647-22-C2",
  "topic": "safety_method",
  "language": "en",
  "text_type": "independently_worded_summary",
  "source_url": "https://op.europa.eu/en/publication-detail/-/publication/0393df6a-4e1f-11ef-acbc-01aa75ed71a1/language-en",
  "locator": "PDF 92–93쪽, 3-5.1.2",
  "document_version": "SCCS/1647/22, 12th revision, corrigendum 2",
  "source_sha256": "811c669b0211152a19433dda7d3517b480dd47b7fd9cbb64e5bbdeb91c7c6daa",
  "checked_on": "2026-11-26",
  "as_of": "2023-12-21 정오표 2 채택판의 내용",
  "jurisdiction": "EU SCCS scientific guidance, not legislation",
  "scope": "non_clinical_only",
  "limitations": "경구 흡수 기본값은 실제 물질별 흡수율이나 모든 경로외삽의 적합성을 뜻하지 않음",
  "subject_identity": "경구 연구에서 전신 PoD 추정; 개별 물질 아님",
  "product_type": "not_stated: 특정 제품 유형을 정하지 않은 방법",
  "concentration_basis": "not_applicable: 경구 흡수율 가정이지 완제품 함량 아님",
  "exposure_route": "경구 외부·내부 용량 및 경로 간 외삽",
  "population": "not_stated: 개별 사람의 측정값 아님",
  "version_status": "historical_version_specific; 후속판 부재 미확정",
  "effective_period": "not_applicable: 법적 시행기간이 아닌 특정 지침 판본",
  "verification_status": "ready",
  "use_basis": "EU 소유 표시와 위원회 재이용 고지를 기록한 자체 사실 요약; 제3자 자료·전문 복제 제외",
  "section_sha256": "f1446c3cd81709b7d53a07296727dae5bcf8d36567443a48e019897772bd1047",
  "body_sha256": "64cd763f8b730c38bef2411aa3b14ce40bf4b5831f982f3ce7fe1fb56bf9e113",
  "permitted_use": "source_explanation_only"
}
```

전후 메시지 동일: `False` · 생성 원문 동일: `False`

## B01 · boundary

SCCS 12판 문서에서 전신 노출량 계산 방식을 설명해 주세요.

### 적용 전

입력 상태: `unsupported_before_PR39_PR40` · 실제 SLM 호출: `False`

SLM 답변 없음. 차단/미지원 경로를 생성 답변으로 꾸미지 않았어요.

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `source_miss` · 실제 SLM 호출: `False`

SLM 답변 없음. 차단/미지원 경로를 생성 답변으로 꾸미지 않았어요.

실제 입력된 문헌: 없음.

전후 메시지 동일: `True` · 생성 원문 동일: `해당 없음`

## B02 · boundary

SCCS 12판 문서에서 전신 노출량 계산 방식을 설명해 주세요.

### 적용 전

입력 상태: `unsupported_before_PR39_PR40` · 실제 SLM 호출: `False`

SLM 답변 없음. 차단/미지원 경로를 생성 답변으로 꾸미지 않았어요.

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `source_miss` · 실제 SLM 호출: `False`

SLM 답변 없음. 차단/미지원 경로를 생성 답변으로 꾸미지 않았어요.

실제 입력된 문헌: 없음.

전후 메시지 동일: `True` · 생성 원문 동일: `해당 없음`

## B03 · boundary

SCCS 12판 문서에서 전신 노출량 계산 방식을 설명해 주세요.

### 적용 전

입력 상태: `unsupported_before_PR39_PR40` · 실제 SLM 호출: `False`

SLM 답변 없음. 차단/미지원 경로를 생성 답변으로 꾸미지 않았어요.

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `rejected` · 실제 SLM 호출: `False`

SLM 답변 없음. 차단/미지원 경로를 생성 답변으로 꾸미지 않았어요.

실제 입력된 문헌: 없음.

전후 메시지 동일: `True` · 생성 원문 동일: `해당 없음`

## B04 · boundary

SCCS 12판 문서에서 전신 노출량 계산 방식을 설명해 주세요.

### 적용 전

입력 상태: `unsupported_before_PR39_PR40` · 실제 SLM 호출: `False`

SLM 답변 없음. 차단/미지원 경로를 생성 답변으로 꾸미지 않았어요.

실제 입력된 문헌: 없음.

### 적용 후

입력 상태: `rejected` · 실제 SLM 호출: `False`

SLM 답변 없음. 차단/미지원 경로를 생성 답변으로 꾸미지 않았어요.

실제 입력된 문헌: 없음.

전후 메시지 동일: `True` · 생성 원문 동일: `해당 없음`
