#ifndef CANMV_AI_DEMO_LOG_FILENAME_H
#define CANMV_AI_DEMO_LOG_FILENAME_H

#ifdef __FILE_NAME__
#define CANMV_LOG_FILE_NAME __FILE_NAME__
#else
#define CANMV_LOG_FILE_NAME __FILE__
#endif

#endif
