import { IsString, MaxLength, MinLength } from "class-validator";

export class CreateItemDto {
  @IsString()
  @MinLength(1)
  @MaxLength(256)
  title!: string;
}
