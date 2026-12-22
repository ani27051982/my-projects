// Author: Animesh Kumar Dubey
package com.animesh.exam.support;

import com.animesh.exam.domain.ApiExceptions.InvalidRequest;
import org.springframework.core.MethodParameter;
import org.springframework.web.bind.support.WebDataBinderFactory;
import org.springframework.web.context.request.NativeWebRequest;
import org.springframework.web.method.support.HandlerMethodArgumentResolver;
import org.springframework.web.method.support.ModelAndViewContainer;

/** Lets a controller method take a Caller parameter. */
public class CallerArgumentResolver implements HandlerMethodArgumentResolver {
    @Override
    public boolean supportsParameter(MethodParameter parameter) {
        return Caller.class.equals(parameter.getParameterType());
    }

    @Override
    public Caller resolveArgument(MethodParameter parameter, ModelAndViewContainer container,
            NativeWebRequest request, WebDataBinderFactory binders) {
        return new Caller(required(request, Caller.TENANT_HEADER), required(request, Caller.USER_HEADER),
                required(request, Caller.ROLE_HEADER));
    }

    private static String required(NativeWebRequest request, String header) {
        String value = request.getHeader(header);
        if (value == null || value.isBlank()) throw new InvalidRequest("the caller has no " + header);
        return value;
    }
}
