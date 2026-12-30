---
name: "오늘밭 AI"
description: "밭에서 함께 쓰는 한국어·베트남어 음성 통역과 작업노트"
colors:
  green: "#08794c"
  deep: "#056741"
  mic: "#068557"
  tint: "#eff8f1"
  red: "#b62423"
  focus: "#136db5"
  ink: "#192e27"
  muted: "#5d6f68"
  line: "#dee6df"
  canvas: "#f7f9f6"
  paper: "#ffffff"
typography:
  headline:
    fontFamily: "'Pretendard Variable', 'Apple SD Gothic Neo', sans-serif"
    fontSize: "2rem"
    fontWeight: 810
    lineHeight: 1.32
    letterSpacing: "-0.03em"
  title:
    fontFamily: "'Pretendard Variable', 'Apple SD Gothic Neo', sans-serif"
    fontSize: "1.38rem"
    fontWeight: 770
    lineHeight: 1.32
    letterSpacing: "-0.03em"
  section:
    fontFamily: "'Pretendard Variable', 'Apple SD Gothic Neo', sans-serif"
    fontSize: "1.125rem"
    fontWeight: 730
    lineHeight: 1.32
    letterSpacing: "-0.03em"
  prompt:
    fontFamily: "'Pretendard Variable', 'Apple SD Gothic Neo', sans-serif"
    fontSize: "1.74rem"
    fontWeight: 800
    lineHeight: 1.5
    letterSpacing: "-0.032em"
  source:
    fontFamily: "'Pretendard Variable', 'Apple SD Gothic Neo', sans-serif"
    fontSize: "1.21rem"
    fontWeight: 590
    lineHeight: 1.5
  translation:
    fontFamily: "'Pretendard Variable', 'Apple SD Gothic Neo', sans-serif"
    fontSize: "1.18rem"
    fontWeight: 550
    lineHeight: 1.48
  action:
    fontFamily: "'Pretendard Variable', 'Apple SD Gothic Neo', sans-serif"
    fontSize: "1.125rem"
    fontWeight: 700
    lineHeight: 1.3
rounded:
  button: "12px"
  translation: "16px"
  panel: "24px"
  panel-mobile: "20px"
  circle: "50%"
spacing:
  icon: "8px"
  row: "10px"
  examples: "12px"
  compact: "16px"
  stack: "18px"
  workspace: "24px"
  transcript: "28px"
components:
  button-primary:
    backgroundColor: "{colors.green}"
    textColor: "{colors.paper}"
    rounded: "{rounded.button}"
    padding: "12px 20px"
    typography: "{typography.action}"
  button-primary-hover:
    backgroundColor: "{colors.deep}"
    textColor: "{colors.paper}"
  button-outline:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.button}"
    padding: "12px 20px"
    typography: "{typography.action}"
  button-quiet:
    textColor: "{colors.muted}"
    rounded: "{rounded.button}"
    padding: "0 9px"
  button-danger:
    backgroundColor: "{colors.red}"
    textColor: "{colors.paper}"
    rounded: "{rounded.button}"
    padding: "12px 20px"
    typography: "{typography.action}"
  button-listen:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.deep}"
    padding: "6px 12px"
    rounded: "11px"
  button-mic:
    backgroundColor: "{colors.mic}"
    textColor: "{colors.paper}"
    rounded: "{rounded.circle}"
  button-mic-recording:
    backgroundColor: "{colors.deep}"
    textColor: "{colors.paper}"
    rounded: "{rounded.circle}"
  language-selected:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.deep}"
    rounded: "{rounded.translation}"
    height: "82px"
  nav-current:
    textColor: "{colors.green}"
    padding: "0 17px"
  translation:
    backgroundColor: "{colors.tint}"
    rounded: "{rounded.translation}"
    padding: "10px 18px 15px"
    typography: "{typography.translation}"
  confirm-input:
    width: "24px"
    height: "24px"
  count:
    textColor: "{colors.green}"
    padding: "3px 9px"
    rounded: "9px"
    backgroundColor: "#e9f5ea"
---

# Design System: 오늘밭 AI

## Overview

**Creative North Star: "의성 사과 상자의 과수원 판화"**

밭과 과수원 그림을 녹음 패널 아래에 두고, 밝게 남은 하늘에 마이크와 짧은 동작 안내를 놓는다. 녹음 중에는 마이크 둘레와 양옆의 파형이 움직인다.

대화 기록에는 그림을 쓰지 않는다. 흰 바탕에 원문을 놓고 바로 아래에 통역문과 듣기 버튼을 묶는다. 작업 순서는 번호로, 다시 확인할 수치는 큰 글자와 테두리로 구분한다.

**Key Characteristics**

- 화면 가운데에 놓인 원형 마이크와 두 겹의 연녹색 고리
- 나란히 놓인 발화자 선택 버튼과 위아래로 짝지은 두 언어
- 대화 기록을 읽는 동안에도 보이는 작업노트 버튼

## Colors

초록은 선택과 실행, 빨강은 위험 확인과 오류, 파랑은 키보드 초점을 나타낸다.

### Primary

- **잎색**은 주요 버튼, 선택선, 켜진 스위치에 쓴다. 포인터를 올린 주요 버튼과 녹음 중인 마이크는 짙은 잎색으로 바뀐다.
- **마이크 초록**은 대기 중인 녹음 버튼에 쓴다. 옅은 초록 바탕은 통역문, 요청 내용, 선택한 작업노트에 쓴다.

### Secondary

- **경고 빨강**은 위험 수치와 확인 동작, 저장 오류를 표시한다. **초점 파랑**은 조작부에서 3px 떨어진 3px 외곽선에 쓴다.

### Neutral

- **유백색 바탕** 위에 흰 패널을 놓는다. 본문은 짙게, 시각과 언어 이름 같은 보조 정보는 옅게 쓴다. 발화 사이에는 1px 구분선을 긋는다.

## Typography

Pretendard Variable을 쓰고 글꼴이 없으면 Apple SD Gothic Neo와 sans-serif 순으로 대체한다. 숫자 폭을 통일해 시각과 수치를 읽기 쉽게 한다.

- **제목**은 화면, 패널, 항목 순으로 작아진다. 세 단계 모두 줄높이는 1.32다.
- **녹음 안내**는 패널 제목보다 크다. 바로 아래에는 손을 뗐을 때 일어나는 일을 적는다.
- **원문과 통역문**은 크기 차이를 작게 둔다. 화면 너비가 1050px 이하면 둘 다 1.1rem, 390px 이하면 1.05rem이다. 베트남어에는 음수 자간을 적용하지 않는다.

## Layout

| 화면 조건 | 배치 |
| --- | --- |
| 기본 | 본문 너비는 화면의 91%, 최대 1140px이다. 녹음과 결과를 1 대 1.05 비율로 나누고 24px 띄운다. 작업노트는 목록에 최소 220px, 기본 30%를 배정한다. |
| 너비 1050px 이하 | 본문 너비를 94%로 늘리고 두 열 사이를 16px로 줄인다. |
| 너비 801px 이상, 높이 850px 이하 | 상단 바를 66px로 줄이고 패널 높이를 520~565px로 맞춘다. |
| 너비 800px 이하 | 최대 570px의 한 열에 녹음, 예시, 결과를 18px 간격으로 쌓는다. 작업노트 목록은 가로로 스크롤한다. 메뉴 아래에 기기 안전 영역을 확보한다. |
| 너비 390px 이하 | 좌우 여백을 14px로 줄인다. 예시 버튼에는 글자만 남긴다. |

## Elevation & Depth

일반 패널은 배경색과 가는 테두리로 나눈다. 마이크는 고리 두 겹과 옅은 그림자로 강조한다. 대화상자가 열리면 뒤 화면을 짙은 반투명 초록으로 덮는다.

- **마이크** `0 9px 17px #00663d29, 0 0 0 13px #caead4, 0 0 0 26px #deefde`
- **대화상자** `0 24px 72px #0d271a35`
- **일시 알림** `0 4px 16px #00291118`

## Shapes

큰 패널의 모서리는 넉넉히 둥글리고 내부 통역문과 버튼은 한 단계씩 작게 둥글린다. 800px 이하에서는 패널 반경을 20px로 줄인다. 마이크와 작업 순서 번호는 원형이다.

## Components

- **메뉴**는 화면 위에서 아이콘과 이름을 한 줄로 보여 준다. 800px 이하에서는 화면 아래에 고정하고 현재 메뉴의 표시선을 버튼 위로 옮긴다.
- **발화자 선택**은 국기, 언어 이름, 역할을 함께 보여 준다. 선택 시 흰 바탕과 초록 테두리를 쓰고 넓은 화면에서 확인 표시를 더한다.
- **마이크**는 누르는 동안 살짝 작아진다. 녹음 중에는 고리가 1.5초 주기로 퍼지고 파형의 높이가 바뀐다.
- **대화 기록**은 제목 옆에 건수를 표시한다. 발화마다 원문 다음에 통역문을 놓고 듣기 버튼을 통역문 오른쪽 위에 둔다.
- **실행 버튼**과 테두리 버튼의 기본 최소 높이는 54px이다. 비우기 같은 보조 동작은 바탕을 채우지 않는다. 사용할 수 없는 주요 버튼은 회색으로 바꾸고 불투명도를 낮춘다.
- **위험 확인**은 붉은 테두리 안에 감지한 값을 2.1rem으로 표시한다. 확인란은 한 변이 24px이고 확인 버튼은 붉은색이다.

## Do's and Don'ts

### Do:

- **Do** 한국어는 어절 단위로 줄을 나누고 베트남어는 자간을 0으로 둔다.
- **Do** 현재 메뉴에는 3px 선을, 선택한 발화자에는 2px 테두리를 표시한다.
- **Do** 동작 줄이기를 설정하면 파동과 전환을 멈추고 안내 문구로 상태를 전한다.

### Don't:

- **Don't** 통역문과 작업 순서 뒤로 과수원 그림을 이어 붙이지 않는다.
- **Don't** 일반 패널에 대화상자의 그림자를 쓰지 않는다.
- **Don't** 위험 수치를 빨간색만으로 구분하지 않는다. 경고 제목과 확인란을 함께 둔다.
